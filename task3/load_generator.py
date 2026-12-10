
import asyncio
import math
import os
from dataclasses import dataclass

import aiohttp


@dataclass
class Results:
    successes: int = 0
    failures: int = 0
    total_response_seconds: float = 0.0
    skipped: int = 0

    def print_summary(self):
        average = (
            f"{1000 * self.total_response_seconds / self.successes:.1f} ms"
            if self.successes
            else "n/a"
        )
        print(
            f"Average response time: {average} | "
            f"Successful requests: {self.successes} | "
            f"Accumulated failures: {self.failures} | "
            f"Skipped starts: {self.skipped}",
            flush=True,
        )


async def send_request(session, target, results):
    loop = asyncio.get_running_loop()
    started = loop.time()

    try:
        async with asyncio.timeout(10):
            async with session.get(target) as response:
                await response.read()
                if not 200 <= response.status < 300:
                    results.failures += 1
                    return
    except (TimeoutError, aiohttp.ClientError):
        results.failures += 1
        return

    results.successes += 1
    results.total_response_seconds += loop.time() - started


async def report_periodically(results):
    while True:
        await asyncio.sleep(5)
        results.print_summary()


async def run(target, frequency):
    loop = asyncio.get_running_loop()
    interval = 1 / frequency
    next_start = loop.time()
    results = Results()
    in_flight = set()
    max_in_flight = 100

    print(f"Target: {target} | Frequency: {frequency:g} requests/s", flush=True)

    async with aiohttp.ClientSession() as session:
        reporter = asyncio.create_task(report_periodically(results))
        try:
            while True:
                await asyncio.sleep(max(0, next_start - loop.time()))
                if len(in_flight) < max_in_flight:
                    task = asyncio.create_task(send_request(session, target, results))
                    in_flight.add(task)
                    task.add_done_callback(in_flight.discard)
                else:
                    results.skipped += 1

                next_start = max(next_start + interval, loop.time())
        finally:
            reporter.cancel()
            for task in in_flight:
                task.cancel()
            await asyncio.gather(reporter, *in_flight, return_exceptions=True)
            results.print_summary()


def main():
    target = os.environ.get("TARGET", "").strip()
    if not target.startswith(("http://", "https://")):
        raise SystemExit("Set TARGET to an HTTP or HTTPS URL.")

    try:
        frequency = float(os.environ.get("FREQUENCY", ""))
    except ValueError:
        raise SystemExit("Set FREQUENCY to a positive number of requests per second.")

    if not math.isfinite(frequency) or not 0 < frequency <= 100:
        raise SystemExit("Set FREQUENCY to a number greater than 0 and at most 100.")

    try:
        asyncio.run(run(target, frequency))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
