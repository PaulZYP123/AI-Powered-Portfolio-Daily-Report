"""Exercise the deployed API against real RDS, deleting only unique test rows."""
import json
from pathlib import Path
from uuid import uuid4
import httpx

def main():
    token=(Path(__file__).resolve().parents[2] / 'rds-databases/stock-crud.env').read_text().strip().split('=',1)[1]
    user='verify-'+uuid4().hex
    with httpx.Client(base_url='http://127.0.0.1:8001',headers={'Authorization':'Bearer '+token},timeout=20) as client:
        try:
            assert client.get('/health').status_code==200
            payload=dict(userid=user,username='Verification',email='verify@example.com',ticker='aapl')
            response=client.post('/stocks',json=payload)
            assert response.status_code==201, response.text
            assert response.json()['ticker']=='AAPL'
            assert client.post('/stocks',json=payload).status_code==409
            response=client.get('/stocks',params={'userid':user})
            assert response.status_code==200 and len(response.json())==1
            assert client.get(f'/stocks/{user}/aapl').status_code==200
            response=client.put(f'/stocks/{user}/AAPL',json=dict(username='Updated',email='updated@example.com',ticker='msft'))
            assert response.status_code==200 and response.json()['ticker']=='MSFT',response.text
            assert client.get(f'/stocks/{user}/AAPL').status_code==404
            response=client.delete(f'/stocks/{user}/MSFT')
            assert response.status_code==204,response.text
            assert client.get(f'/stocks/{user}/MSFT').status_code==404
            assert client.get('/stocks',headers={'Authorization':'Bearer wrong'}).status_code==401
            print('Live RDS create/read/update/delete, duplicate handling, normalization and authentication passed.')
        finally:
            for ticker in ['AAPL','MSFT']:
                response=client.delete(f'/stocks/{user}/{ticker}')
                assert response.status_code in [204,404],response.text
            response=client.get('/stocks',params={'userid':user})
            assert response.json()==[],response.text
            print('Verification rows removed.')

if __name__=='__main__':
    main()
