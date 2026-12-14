# Quick checks

## API CRUD

Replace `TOKEN` with your API token. Use a unique test user.

```bash
# Create
curl -X POST http://localhost:8001/stocks -H 'Authorization: Bearer TOKEN' -H 'Content-Type: application/json' -d '{"userid":"test-user","username":"Test","email":"test@example.com","ticker":"AAPL"}'

# Read
curl http://localhost:8001/stocks/test-user/AAPL -H 'Authorization: Bearer TOKEN'

# Update
curl -X PUT http://localhost:8001/stocks/test-user/AAPL -H 'Authorization: Bearer TOKEN' -H 'Content-Type: application/json' -d '{"username":"Updated","email":"test@example.com","ticker":"AAPL"}'

# Delete (after database checks)
curl -X DELETE http://localhost:8001/stocks/test-user/AAPL -H 'Authorization: Bearer TOKEN'
```

## Databases

Open stocks:

```bash
psql-stocks
```

```sql
SELECT * FROM public.user_stocks WHERE userid = 'test-user';
\q
```

Open results:

```bash
psql-results
```

```sql
SELECT * FROM public.results WHERE ticker = 'AAPL' ORDER BY time DESC LIMIT 5;
\q
```

## Job logs

```bash
sudo journalctl -u ticker-scheduler.service \
  --since "2 hours ago" --no-pager
```

Done: CRUD works, the job succeeds, and a fresh analysis row appears in results.
