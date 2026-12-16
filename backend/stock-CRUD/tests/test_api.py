import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import psycopg
from api.app import app, get_repository

STOCK = dict(userid='u1', username='Alice', email='alice@example.com', ticker='AAPL')

class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = patch.dict(os.environ, STOCK_CRUD_API_KEY='test-token')
        self.env.start()
        self.repo = AsyncMock()
        app.dependency_overrides[get_repository] = lambda: self.repo
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                        headers={'Authorization':'Bearer test-token'})

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.clear()
        self.env.stop()

    async def test_authentication_required(self):
        for method, url, body in [('GET','/stocks',None), ('POST','/stocks',STOCK),
                                   ('PUT','/stocks/u1/AAPL',{k:v for k,v in STOCK.items() if k!='userid'}),
                                   ('DELETE','/stocks/u1/AAPL',None)]:
            response = await self.client.request(method,url,json=body,headers={'Authorization':'Bearer wrong'})
            self.assertEqual(response.status_code,401)
        self.repo.create.assert_not_awaited()

    async def test_create_normalizes_ticker(self):
        self.repo.create.return_value=STOCK
        response=await self.client.post('/stocks',json={**STOCK,'ticker':' aapl '})
        self.assertEqual(response.status_code,201)
        self.assertEqual(response.json(),STOCK)
        self.assertEqual(self.repo.create.call_args.args[0].ticker,'AAPL')

    async def test_validation(self):
        for fields in [{'email':'invalid'}, {'ticker':'bad ticker'}, {'username':''}, {'userid':'bad/id'}, {'extra':1}]:
            response=await self.client.post('/stocks',json={**STOCK,**fields})
            self.assertEqual(response.status_code,422)
        self.repo.create.assert_not_awaited()

    async def test_list_filter_and_pagination(self):
        self.repo.list.return_value=[STOCK]
        response=await self.client.get('/stocks?userid=u1&limit=5&offset=2')
        self.assertEqual(response.status_code,200)
        self.repo.list.assert_awaited_once_with('u1',5,2)
        self.assertEqual((await self.client.get('/stocks?limit=0')).status_code,422)

    async def test_missing_and_duplicate(self):
        self.repo.get.return_value=None
        self.assertEqual((await self.client.get('/stocks/u1/AAPL')).status_code,404)
        self.repo.create.side_effect=psycopg.errors.UniqueViolation('internal details')
        response=await self.client.post('/stocks',json=STOCK)
        self.assertEqual(response.status_code,409)
        self.assertNotIn('internal',response.text)

    async def test_update_and_delete(self):
        self.repo.update.return_value={**STOCK,'ticker':'MSFT'}
        response=await self.client.put('/stocks/u1/aapl',json=dict(username='Alice',email='alice@example.com',ticker='msft'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['ticker'],'MSFT')
        self.assertEqual(self.repo.update.call_args.args[:2],('u1','AAPL'))
        self.repo.delete.return_value={'userid':'u1'}
        response=await self.client.delete('/stocks/u1/AAPL')
        self.assertEqual(response.status_code,204)
        self.assertEqual(response.content,b'')

    async def test_delete_by_email_requires_authentication_and_valid_address(self):
        path = '/stocks/by-email'
        response = await self.client.request('DELETE', path, json={'email': STOCK['email']},
                                             headers={'Authorization': 'Bearer wrong'})
        self.assertEqual(response.status_code, 401)
        response = await self.client.request('DELETE', path, json={'email': 'invalid'})
        self.assertEqual(response.status_code, 422)
        self.repo.delete_by_email.assert_not_awaited()

    async def test_delete_by_email_returns_count(self):
        self.repo.delete_by_email.side_effect = [3, 0]
        for count in (3, 0):
            response = await self.client.request('DELETE', '/stocks/by-email',
                                                 json={'email': '  alice@example.com  '})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'deleted_count': count})
        self.repo.delete_by_email.assert_awaited_with('alice@example.com')

    @patch.dict(os.environ, STOCK_UNSUBSCRIBE_URL='https://digest.example.com/unsubscribe',
                STOCK_UNSUBSCRIBE_SECRET='test-signing-key')
    async def test_unsubscribe_requires_confirmation_and_signed_recipient(self):
        from emailing.unsubscribe import unsubscribe_url

        url = unsubscribe_url(STOCK['email'])
        self.client.headers.pop('Authorization')
        response = await self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('<form method="post">', response.text)
        self.repo.delete_by_email.assert_not_awaited()

        replacement = '0' if url[-1] != '0' else '1'
        response = await self.client.post(url[:-1] + replacement)
        self.assertEqual(response.status_code, 400)
        self.repo.delete_by_email.assert_not_awaited()

        self.repo.delete_by_email.side_effect = [3, 0]
        for _ in range(2):
            response = await self.client.post(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn('Unsubscribe successful', response.text)
        self.assertEqual(self.repo.delete_by_email.await_count, 2)
        self.repo.delete_by_email.assert_awaited_with(STOCK['email'], trim_stored_email=True)

        self.repo.delete_by_email.side_effect = psycopg.OperationalError('secret details')
        response = await self.client.post(url)
        self.assertEqual(response.status_code, 503)
        self.assertIn('Unsubscribe unavailable', response.text)
        self.assertNotIn('secret details', response.text)

    async def test_database_failure_safe(self):
        self.repo.list.side_effect=psycopg.OperationalError('secret details')
        response=await self.client.get('/stocks')
        self.assertEqual(response.status_code,503)
        self.assertNotIn('secret',response.text)
