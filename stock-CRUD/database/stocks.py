"""Parameterized SQL using the dedicated user_stocks CRUD account."""
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


class StocksRepository:
    async def query(self, statement, parameters=(), *, many=False):
        config = json.loads(Path(os.environ.get(
            'STOCK_CRUD_DB_CONFIG', Path(__file__).resolve().parents[2] / 'rds-databases' / 'stock_crud.connection.json'
        )).read_text())
        connection = await psycopg.AsyncConnection.connect(
            **config, connect_timeout=5, options='-c statement_timeout=10000', row_factory=dict_row)
        async with connection:
            cursor = await connection.execute(statement, parameters)
            return await cursor.fetchall() if many else await cursor.fetchone()

    async def health(self):
        await self.query('SELECT 1 AS ready')

    async def list(self, userid, limit, offset):
        if userid is None:
            return await self.query('SELECT userid, username, email, ticker FROM public.user_stocks '
                                    'ORDER BY userid, ticker LIMIT %s OFFSET %s', (limit, offset), many=True)
        return await self.query('SELECT userid, username, email, ticker FROM public.user_stocks '
                                'WHERE userid = %s ORDER BY ticker LIMIT %s OFFSET %s',
                                (userid, limit, offset), many=True)

    async def get(self, userid, ticker):
        return await self.query('SELECT userid, username, email, ticker FROM public.user_stocks '
                                'WHERE userid = %s AND ticker = %s', (userid, ticker))

    async def list_by_email(self, email, limit, offset):
        return await self.query('SELECT userid, username, email, ticker FROM public.user_stocks '
                                'WHERE btrim(email) = %s ORDER BY ticker, userid LIMIT %s OFFSET %s',
                                (email, limit, offset), many=True)

    async def create(self, stock):
        return await self.query('INSERT INTO public.user_stocks (userid, username, email, ticker) '
                                'VALUES (%s, %s, %s, %s) RETURNING userid, username, email, ticker',
                                (stock.userid, stock.username, stock.email, stock.ticker))

    async def update(self, userid, ticker, stock):
        return await self.query('UPDATE public.user_stocks SET username = %s, email = %s, ticker = %s '
                                'WHERE userid = %s AND ticker = %s RETURNING userid, username, email, ticker',
                                (stock.username, stock.email, stock.ticker, userid, ticker))

    async def delete(self, userid, ticker):
        return await self.query('DELETE FROM public.user_stocks WHERE userid = %s AND ticker = %s '
                                'RETURNING userid', (userid, ticker))

    async def update_owned(self, email, userid, ticker, details):
        return await self.query('UPDATE public.user_stocks SET username = %s, ticker = %s '
                                'WHERE userid = %s AND ticker = %s AND btrim(email) = %s '
                                'RETURNING userid, username, email, ticker',
                                (details.username, details.ticker, userid, ticker, email))

    async def delete_owned(self, email, userid, ticker):
        return await self.query('DELETE FROM public.user_stocks WHERE userid = %s AND ticker = %s '
                                'AND btrim(email) = %s RETURNING userid', (userid, ticker, email))

    async def delete_by_email(self, email, *, trim_stored_email=False):
        # Digests group older rows by the trimmed address they were sent to.
        address = 'btrim(email)' if trim_stored_email else 'email'
        row = await self.query(
            f'WITH deleted AS (DELETE FROM public.user_stocks WHERE {address} = %s RETURNING 1) '
            'SELECT count(*) AS deleted_count FROM deleted',
            (email,),
        )
        return row['deleted_count']
