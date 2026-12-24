"""Stock records and fee-aware accounting, without a GUI dependency."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

ZERO = Decimal("0")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def decimal(value) -> Decimal:
    try:
        if isinstance(value, (float, bool)):
            raise ValueError("Enter a decimal number.")
        result = Decimal(value)
        if not result.is_finite():
            raise ValueError("Enter a finite decimal number.")
        return result
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Enter a decimal number.") from exc


@dataclass(frozen=True)
class Instrument:
    symbol: str
    company: str
    exchange: str = ""
    cik: str = ""
    currency: str = ""

    @property
    def key(self) -> str:
        return f"{self.exchange}:{self.symbol}" if self.exchange else self.symbol


@dataclass(frozen=True)
class Quote:
    observed_at: datetime
    price: Decimal
    currency: str
    provider: str
    is_close: bool = False


@dataclass(frozen=True)
class Lot:
    kind: str
    date: str
    shares: Decimal
    price: Decimal
    fees: Decimal = ZERO


@dataclass(frozen=True)
class Position:
    id: str
    node_id: str
    instrument: Instrument
    mode: str
    added_at: str
    added_price: Decimal | None
    added_provider: str
    added_currency: str
    notes: str = ""


@dataclass(frozen=True)
class Metrics:
    shares: Decimal | None = None
    basis: Decimal | None = None
    value: Decimal | None = None
    change: Decimal | None = None
    percent: Decimal | None = None
    per_share: Decimal | None = None
    realized: Decimal | None = None


def percentage(delta: Decimal, basis: Decimal) -> Decimal | None:
    return delta * 100 / basis if basis else None


def position_metrics(position: Position, lots: list[Lot], quote: Quote | None) -> Metrics:
    if position.mode == "watching":
        basis = position.added_price
        if (quote is None or basis is None or quote.currency != position.added_currency
                or (quote.provider == "mock/offline") != (position.added_provider == "mock/offline")):
            return Metrics()
        change = quote.price - basis
        return Metrics(percent=percentage(change, basis), per_share=change)

    shares, basis, realized = lot_totals(lots)
    if quote is None or quote.currency != position.instrument.currency or quote.provider == "mock/offline":
        return Metrics(shares=shares, basis=basis, realized=realized)
    value = shares * quote.price
    change = value - basis
    return Metrics(shares, basis, value, change, percentage(change, basis),
                   change / shares if shares else None, realized)


def lot_totals(lots: list[Lot]) -> tuple[Decimal, Decimal, Decimal]:
    """FIFO after fees. Equal-date transactions retain their ledger order."""
    open_lots: list[tuple[Decimal, Decimal]] = []
    realized = ZERO
    for lot in sorted(lots, key=lambda item: item.date):
        if lot.kind == "buy":
            open_lots.append((lot.shares, lot.shares * lot.price + lot.fees))
        elif lot.kind == "sell":
            realized += lot.shares * lot.price - lot.fees - consume_lots(open_lots, lot.shares)
        elif lot.kind == "dividend":
            realized += lot.shares * lot.price - lot.fees
        else:
            raise ValueError("Unknown stock transaction type.")
    return (sum((shares for shares, _ in open_lots), ZERO),
            sum((basis for _, basis in open_lots), ZERO), realized)


def consume_lots(open_lots: list, remaining: Decimal) -> Decimal:
    cost = ZERO
    while remaining and open_lots:
        shares, basis = open_lots[0]
        used = min(remaining, shares)
        used_basis = basis if used == shares else basis * used / shares
        cost += used_basis
        remaining -= used
        if used == shares:
            open_lots.pop(0)
        else:
            open_lots[0] = (shares - used, basis - used_basis)
    if remaining:
        raise ValueError("A sale exceeds the shares held on that date.")
    return cost


@dataclass(frozen=True)
class Filing:
    accession: str
    symbol: str
    cik: str
    form: str
    filed: str
    reported: str
    url: str
    source_id: str = ""
    read: bool = False
