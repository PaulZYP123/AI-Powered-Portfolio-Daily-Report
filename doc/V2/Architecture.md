# V2 Architecture

PortfolioNews collects news once per tracked ticker and uses the same analysis in every subscriber’s digest. V2 groups related headlines into stories and gives the language model five days of historical context to compare earlier sentiment with actual price movements.

## User stocks CRUD

A client calls the watchlist API with `curl` to create, read, update, or delete a subscription. Each record links a user and email address to a ticker.

![A curl request passes through the CRUD service to User Stocks in RDS](images/user-stocks-crud.png)

## News collection and analysis

At 9 a.m., the scheduler combines all watchlists and queues each distinct ticker once. The crawling module in `news-crawler` fetches Google News RSS articles and removes publisher names from headlines before encoding. The analysis module saves a sentiment label and summary for each ticker in RDS.

![The scheduler queues unique tickers for RSS collection, encoding, and LLM analysis](images/news-analysis.png)

## Headline encoding and clustering

Redis checks a hash of each title to skip duplicates. The encoding and clustering module processes up to 32 headlines per batch and converts them into vectors that help group similar articles. Each cluster earns points for new sources and early coverage. Keywords such as “earnings” raise its score, while “opinion” lowers it.

![Unique headlines are encoded in batches and stored as articles and scored clusters in Redis](images/headline-clustering.png)

## Sentiment analysis with historical context

For each ticker, the analysis module selects up to three of today’s highest-scoring clusters with scores above 4. It pairs the earliest and latest articles in each cluster with five days of past summaries, sentiment labels, and returns from Hive. The model compares earlier assessments with price movements and returns today’s ticker, sentiment, and summary as JSON.

![Redis supplies today’s top stories and Hive supplies past results and returns for the LLM prompt](images/sentiment-analysis.png)

## Email digest

At 11 a.m., the scheduler groups tickers by email address and queues one job per recipient. The email service retrieves matching results and sends a digest with each ticker’s sentiment, summary, and an option to unsubscribe.

![The email worker matches each watchlist to stored results and sends a personalized digest](images/email-digest.png)

## Daily warehouse load

At 11 p.m., the loader queues the day’s new analysis results and requests each ticker’s opening and closing prices. It calculates the percentage change as `100 × (close − open) / open` and stores it alongside the analysis in Hive for future comparisons.

![The nightly job combines analysis results with market prices and writes daily returns to Hive](images/warehouse-load.png)

## Services

| Service | Module | Responsibility |
| --- | --- | --- |
| Email verification and watchlist API | — | Verify email ownership and let subscribers manage their tickers. |
| Ticker scheduler | — | Read all watchlists and publish one crawl job per distinct ticker. |
| news-crawler | News crawling | Fetch RSS articles, normalize titles, and discard duplicates. |
|  | Headline encoding and clustering | Generate title vectors, group related articles, and update cluster scores. |
|  | Sentiment analysis | Select stories, retrieve historical comparisons, and validate the model’s response before saving it. |
| Digest worker | — | Match results to recipients, send emails, and record deliveries. |
| Warehouse loader | — | Pair each day’s analysis with market returns for later prompts. |

## Databases

| Store | Data | How it is used |
| --- | --- | --- |
| User Stocks · Amazon RDS for PostgreSQL | User ID, username, email, and ticker | The scheduler groups records by ticker for crawling and by email for delivery. |
| News and clusters · Redis | Title hashes, article metadata, vectors, cluster membership, sources, and scores | A 36-hour lifetime keeps recent stories available for deduplication and ranking. |
| Results · Amazon RDS for PostgreSQL | Job ID, ticker, completion time, sentiment, and summary | Digest workers and the warehouse loader read the same analysis records. |
| Historical data · Apache Hive | Daily analysis and market data by ticker and date | The V2 prompt uses five days of history to compare sentiment with returns. |

## Tech Stack

The prototype column describes the checked-in implementation. The production column suggests how to operate the V2 workflows on AWS.

| Prototype | Production Level (Recommended) | What it does |
| --- | --- | --- |
| HTML, CSS, vanilla JavaScript, and `curl` | Amazon S3 and CloudFront | **Frontend.** Serve the watchlist interface and route API requests. |
| Python, FastAPI, Uvicorn, and Pydantic | Containerized Python services on Amazon ECS with Fargate | **Backend.** Handle subscriptions, validate requests, and run workers. |
| Cron and systemd | EventBridge Scheduler and ECS tasks | **Scheduling.** Start ticker collection, digest delivery, and warehouse loads. |
| Apache Kafka and aiokafka for tickers | Amazon SQS with separate queues and dead-letter queues | **Messaging.** Distribute jobs and isolate repeated failures. |
| Google News RSS, HTTPX, and feedparser | Licensed financial news feed and HTTPX | **News ingestion.** Retrieve headlines, publisher details, and article links. |
| Redis, redis-py, and Lua | Amazon ElastiCache and batch encoding within `news-crawler` | **News processing.** Deduplicate headlines and maintain V2 article vectors and ranked clusters. |
| OpenAI API with a Gemini adapter | Evaluated model version with schema validation | **Analysis.** Generate a structured sentiment label and summary per ticker. |
| Amazon RDS for PostgreSQL, psycopg, and local SQLite | Multi-AZ RDS for PostgreSQL with shared session and delivery tables | **Application storage.** Persist watchlists, results, sessions, and delivery records. |
| Amazon SES via AWS CLI | Amazon SES via Boto3 with bounce and complaint handling | **Email.** Send sign-in links and personalized digests. |
| yfinance, Apache Hive in Docker, and local Parquet files | Licensed market data, Amazon S3, AWS Glue Data Catalog, and Athena | **Historical analysis.** Store daily market data and query prior results by ticker and date. |
