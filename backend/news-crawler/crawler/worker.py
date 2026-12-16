"""Consume scheduled crawl jobs and run the crawler directly."""

import asyncio
import logging
import os
import signal
import time
from uuid import UUID

import httpx
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from pydantic import ValidationError

from crawler.request import CrawlRequest
from crawler.service import CrawlError, NewsCrawler, redis_client
from llm_analysis.headline_analysis import request_deadline

LOGGER = logging.getLogger(__name__)
CRAWL_TIMEOUT_SECONDS = 90
CRAWL_ATTEMPTS = 3


class CrawlJob(CrawlRequest):
    job_id: UUID


async def process_job(crawler, job):
    for attempt in range(1, CRAWL_ATTEMPTS + 1):
        token = request_deadline.set(time.monotonic() + CRAWL_TIMEOUT_SECONDS)
        try:
            async with asyncio.timeout(CRAWL_TIMEOUT_SECONDS):
                result = await crawler.crawl(job.ticker, hours=job.hours, job_id=job.job_id)
            status = result["analysis"]["status"]
            if status != "analysis_failed":
                LOGGER.info("Processed job_id=%s ticker=%s status=%s", job.job_id, job.ticker, status)
                return None
            failure = status
        except (CrawlError, TimeoutError) as exc:
            failure = type(exc).__name__
        finally:
            request_deadline.reset(token)

        LOGGER.warning("Crawl failed job_id=%s ticker=%s attempt=%d reason=%s",
                       job.job_id, job.ticker, attempt, failure)
        if attempt < CRAWL_ATTEMPTS:
            await asyncio.sleep(2 ** (attempt - 1))
    return failure


async def consume(consumer, producer, dead_letter_topic, crawler):
    async for message in consumer:
        source = TopicPartition(message.topic, message.partition)
        try:
            job = CrawlJob.model_validate_json(message.value)
        except ValidationError:
            failure = "invalid_job"
        else:
            failure = await process_job(crawler, job)

        if failure is not None:
            origin = f"{message.topic}:{message.partition}:{message.offset}"
            await producer.send_and_wait(
                dead_letter_topic, key=message.key or origin.encode(), value=message.value,
                headers=[("source", origin.encode()), ("failure", failure.encode())],
            )
            LOGGER.error("Sent failed crawl to %s source=%s reason=%s", dead_letter_topic, origin, failure)

        # Advance this partition only after processing or durable failure routing.
        await consumer.commit({source: message.offset + 1})


async def run():
    brokers = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
    topic = os.getenv("KAFKA_CRAWL_TOPIC", "ticker-crawl-jobs")
    dead_letter_topic = os.getenv("KAFKA_CRAWL_DEAD_LETTER_TOPIC", f"{topic}.dead-letter")
    group_id = os.getenv("KAFKA_CRAWL_GROUP", "news-crawler")
    if topic == dead_letter_topic:
        raise ValueError("Crawl and dead-letter topics must differ")

    async with redis_client() as db, httpx.AsyncClient(
        follow_redirects=True, headers={"User-Agent": "EquityNewsCrawler/1.0"},
    ) as http:
        await db.ping()
        consumer = AIOKafkaConsumer(
            topic, bootstrap_servers=brokers, group_id=group_id, enable_auto_commit=False,
            auto_offset_reset="earliest", max_poll_interval_ms=360_000,
        )
        producer = AIOKafkaProducer(bootstrap_servers=brokers, acks="all", request_timeout_ms=10_000)
        try:
            await producer.start()
            await consumer.start()
            LOGGER.info("Consuming topic=%s group=%s", topic, group_id)
            await consume(consumer, producer, dead_letter_topic, NewsCrawler(db, http))
        finally:
            await asyncio.gather(consumer.stop(), producer.stop())


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await run()
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
