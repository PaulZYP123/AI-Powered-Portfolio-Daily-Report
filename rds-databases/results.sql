BEGIN;
CREATE TABLE public.results (
    jobid UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticker TEXT NOT NULL,
    time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    summary TEXT NOT NULL,
    sentiment TEXT NOT NULL
);
COMMIT;
