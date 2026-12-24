"""Provider adapters and per-instrument single-flight quote caching."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from threading import Lock
from typing import Protocol

from .models import Instrument, Quote, decimal, utc_now

MOCK = "mock/offline"
TWELVE = "Twelve Data"
HISTORY_DAYS = 90


class QuoteProvider(Protocol):
    name: str

    def lookup(self, symbol, context) -> list[Instrument]: ...
    def quote(self, instrument, context) -> Quote: ...
    def history(self, instrument, context) -> list[Quote]: ...


class MockProvider:
    name = MOCK

    def lookup(self, symbol, context):
        return [Instrument(symbol, symbol, currency="")]

    @staticmethod
    def _price(instrument, day):
        seed = int.from_bytes(hashlib.sha256(instrument.key.encode()).digest()[:4])
        return Decimal(2500 + seed % 17500 + (day.toordinal() + seed) % 525) / 100

    def quote(self, instrument, context):
        now = utc_now().replace(second=0, microsecond=0)
        return Quote(now, self._price(instrument, now.date()), instrument.currency or "USD", MOCK)

    def history(self, instrument, context):
        today = utc_now().date()
        dates = [today - timedelta(days=i) for i in range(1, HISTORY_DAYS + 1)]
        return [Quote(datetime.combine(day, time.min, timezone.utc),
                      self._price(instrument, day), instrument.currency or "USD", MOCK, True)
                for day in dates if day.weekday() < 5]


class TwelveDataProvider:
    name = TWELVE

    def __init__(self, network, api_key):
        self.network = network
        self.api_key = api_key

    def _request(self, endpoint, context, **params):
        response = self.network.get_bytes(
            f"https://api.twelvedata.com/{endpoint}", params={**params, "apikey": self.api_key},
            max_bytes=512 * 1024, timeout=12, task_context=context,
        )
        data = json.loads(response.content, parse_float=Decimal)
        if data.get("status") == "error":
            raise RuntimeError("Twelve Data rejected the request. Check the API key, market coverage and quota.")
        return data

    def lookup(self, symbol, context):
        values = self._request("symbol_search", context, symbol=symbol, outputsize=20)
        return [Instrument(item["symbol"], item.get("instrument_name") or item["symbol"],
                           item.get("exchange") or "", currency=item.get("currency") or "")
                for item in values.get("data", ()) if item.get("symbol", "").upper() == symbol]

    @staticmethod
    def _key(instrument):
        return {"symbol": instrument.symbol, **({"exchange": instrument.exchange} if instrument.exchange else {})}

    def quote(self, instrument, context):
        data = self._request("quote", context, **self._key(instrument))
        return self._observation(data["close"], data["currency"], data["timestamp"])

    def history(self, instrument, context):
        data = self._request("time_series", context, interval="1day", outputsize=HISTORY_DAYS,
                             **self._key(instrument))
        currency = data["meta"]["currency"]
        points = []
        for row in data.get("values", ()):
            stamp = datetime.fromisoformat(row["datetime"]).replace(tzinfo=timezone.utc)
            if stamp.date() < utc_now().date():
                points.append(self._observation(row["close"], currency, stamp, is_close=True))
        return points

    def _observation(self, price, currency, stamp, is_close=False):
        amount = decimal(price)
        if not currency or amount <= 0:
            raise ValueError("Twelve Data returned an invalid quote.")
        if not isinstance(stamp, datetime):
            stamp = datetime.fromtimestamp(int(stamp), timezone.utc)
        return Quote(stamp, amount, currency, self.name, is_close)


@dataclass(frozen=True)
class QuoteState:
    quote: Quote | None
    stale: bool
    offline: bool


class QuoteService:
    def __init__(self, repository, provider, ttl_seconds=300, clock=utc_now):
        self.repository = repository
        self.provider = provider
        self.ttl = timedelta(seconds=max(1, ttl_seconds))
        self.clock = clock
        self._lock = Lock()
        self._pending = {}

    def refresh(self, instrument, context, *, force=False, history=False):
        from concurrent.futures import Future

        with self._lock:
            existing = self._pending.get(instrument.key)
            if existing is None:
                self._pending[instrument.key] = future = Future()
        if existing is not None:
            return existing.result()
        try:
            result = self._refresh(instrument, context, force, history)
            future.set_result(result)
            return result
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                self._pending.pop(instrument.key, None)

    def _refresh(self, instrument, context, force, history):
        old, checked, failed = self.repository.quote_state(instrument.key, self.provider.name)
        if self.provider.name == MOCK and old and old.provider != MOCK:
            return self.state(old, True)
        if force or not checked or self.clock() - checked >= self.ttl:
            try:
                quote = self.provider.quote(instrument, context)
                if instrument.currency and instrument.currency != quote.currency:
                    raise ValueError("Quote currency differs from the confirmed instrument.")
            except Exception:
                context.raise_if_cancelled()
                self.repository.record_check(instrument.key, self.provider.name, self.clock(), True)
                return QuoteState(old, True, True)
            self.repository.save_quotes(instrument.key, [quote], checked=self.clock())
            old, failed = quote, False
        if history and not failed and self.repository.history_due(instrument.key, self.provider.name, self.clock()):
            try:
                points = self.provider.history(instrument, context)
            except Exception:
                context.raise_if_cancelled()
            else:
                self.repository.save_quotes(instrument.key, points, history_checked=self.clock(),
                                            provider=self.provider.name)
        return self.state(old, failed)

    def state(self, quote, failed):
        offline = failed or self.provider.name == MOCK or bool(quote and quote.provider == MOCK)
        return QuoteState(quote, failed or quote is None or self.clock() - quote.observed_at >= self.ttl, offline)
