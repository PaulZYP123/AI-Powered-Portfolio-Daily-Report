BEGIN;
CREATE TABLE public.user_stocks (
    userid TEXT NOT NULL,
    username TEXT NOT NULL,
    email TEXT NOT NULL,
    ticker TEXT NOT NULL,
    PRIMARY KEY (userid, ticker)
);
COMMIT;
