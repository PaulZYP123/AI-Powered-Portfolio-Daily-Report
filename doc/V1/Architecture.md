# V1 Architecture

## User stocks CRUD

A client uses `curl` to call the CRUD service, which creates, reads, updates, and deletes stock records in the User Stocks database.

![curl requests flow through the CRUD service to the User Stocks database](images/user-stocks-crud.png)

## News collection and analysis

At 9 a.m., a scheduled job reads stock tickers from the user database, removes duplicates, and queues each unique ticker. A crawler collects relevant news and uses Redis to deduplicate articles by title. The analysis service calls an LLM API and stores the output in the results database.

![Scheduled ticker collection feeds a news crawler and LLM analysis pipeline](images/news-analysis.png)

## Email digest

At 11 a.m., a scheduled job queues each recipient’s email address and tracked tickers. The email service retrieves the matching analysis results and sends a digest with a sentiment summary for each ticker and an opt-out option.

![Scheduled email workflow matches each recipient’s tickers to stored analysis results](images/email-digest.png)

## Tech Stack

The prototype column reflects the checked-in services and deployment configuration. The production recommendations keep the application on AWS and retain the existing Python APIs, PostgreSQL databases, and email provider.

| Prototype | Production Level (Recommended) | What it does |
| --- | --- | --- |
| Python 3.11, FastAPI, Uvicorn, and Pydantic | Python, FastAPI, Uvicorn, and Pydantic | **Backend.** Serves watchlist CRUD, subscription management, email verification, and crawler endpoints. Validates API requests and analysis output. |
| HTML, CSS, vanilla JavaScript, `curl`, and FastAPI interactive docs | Existing static frontend on Amazon S3 and CloudFront, with API routes on the same domain | **Frontend.** Lets subscribers sign in and manage their stock watchlists. `curl` and the interactive API docs support development and smoke checks. [CloudFront and S3](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html) |
| Caddy on Amazon EC2 with automatic TLS and DNS | CloudFront, Application Load Balancer, and AWS Certificate Manager | **HTTPS routing.** Serves the public site and routes subscription, verification, and unsubscribe requests to the appropriate backend. [ECS load balancing](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-load-balancing.html) |
| Email sign-in links, secure session cookies, SQLite, and a shared bearer token for the management API | Email sign-in links and secure cookies, with sessions in PostgreSQL and scoped credentials for management clients | **Authentication.** Verifies email ownership, restricts subscribers to their own watchlists, and gives management clients separately scoped access. Shared session storage lets every API replica resolve a sign-in. |
| Private Amazon RDS for PostgreSQL instances, SQL, psycopg, and `psql` | Private Multi-AZ Amazon RDS for PostgreSQL with automated backups and psycopg | **Application data.** Stores watchlists and analysis results. The application uses database roles scoped to each service. [RDS Multi-AZ](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html) |
| Redis 6 on EC2, redis-py, and Lua | Amazon ElastiCache for Valkey with automatic failover and cluster mode disabled | **News cache.** Stores recent news and deduplicates headlines by title with an atomic Lua script. A single shard preserves the script’s existing multi-key access pattern. [ElastiCache replication](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Replication.Redis.Groups.html) |
| Single-broker Apache Kafka in KRaft mode, Java, and aiokafka | Amazon SQS Standard with a dead-letter queue and Boto3 | **Crawl queue.** Sends one job per unique ticker and routes repeatedly failing jobs to a dead-letter queue. The migration replaces the Kafka producer and consumer and preserves stable job IDs so redelivery cannot create duplicate result rows. [SQS Standard queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html) |
| Linux cron and systemd | Amazon EventBridge Scheduler and Amazon ECS scheduled tasks | **Job scheduling.** Runs ticker dispatch and email delivery. The checked-in cron files start dispatch at 9 a.m. and the digest at 10 a.m. Toronto time. The digest diagram shows 11 a.m. [Scheduled ECS tasks](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/tasks-scheduled-eventbridge-scheduler.html) |
| Google News RSS, HTTPX, and feedparser | Licensed financial news API, such as Benzinga Newsfeed, accessed through HTTPX | **News ingestion.** Fetches recent headlines for each ticker. Choose a feed license that covers analysis and email summaries. [Benzinga Newsfeed API](https://www.benzinga.com/apis/blog/mastering-the-benzinga-newsfeed-api) |
| OpenAI API and Python SDK with `gpt-4o-mini` configured by default in the deployment. A Gemini adapter is also available. | OpenAI API with a pinned, evaluated model and schema-validated output | **Sentiment analysis.** Turns each ticker’s headlines into a sentiment label and short summary for storage and email delivery. |
| Amazon SES v2 via AWS CLI, Python HTML and text templates, and signed unsubscribe links | Amazon SES v2 via Boto3, with production sending access, DKIM, and bounce and complaint handling | **Email delivery.** Sends sign-in links and watchlist digests with unsubscribe links. Handles delivery feedback so repeat sends can be suppressed for affected addresses. [SES production access](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) |
| Local SQLite delivery ledger and file locking | PostgreSQL delivery ledger with a unique recipient-and-result key and transactional claims | **Digest delivery state.** Coordinates concurrent workers and avoids resending results already recorded as delivered. |
| Amazon Linux on EC2, Python virtual environments, and systemd | Docker, Amazon ECR, and Amazon ECS on AWS Fargate | **Runtime.** Packages and runs the HTTP services, queue worker, and scheduled jobs. [AWS Fargate for Amazon ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate.html) |
| EC2 instance roles, VPC security groups, and local credential files | ECS task roles, private VPC subnets and security groups, and AWS Secrets Manager | **Service access and secrets.** Limits each service’s access to AWS resources and manages database, LLM, and signing credentials. [ECS IAM roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/security-iam-roles.html) |
| Python logging, systemd journal, `unittest`, and smoke scripts | Amazon CloudWatch Logs and alarms, with the existing tests in CI | **Monitoring and verification.** Tracks job failures, queue backlog, and email delivery problems. Runs API and worker checks before releases. [ECS monitoring](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/cloudwatch-metrics.html) |
| Bash deployment scripts, Python provisioning scripts, and AWS CLI | AWS CDK (Python) and AWS CodeBuild | **Provisioning and builds.** Defines infrastructure as code and builds, tests, and publishes container images. [AWS CDK for Python](https://docs.aws.amazon.com/cdk/v2/guide/work-with-cdk-python.html), [CodeBuild to ECR](https://docs.aws.amazon.com/codebuild/latest/userguide/sample-docker.html) |
