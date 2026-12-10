"""Deterministic dialing policy. UTC instants in storage, IANA zone at boundaries."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re

import phonenumbers
from pydantic import BaseModel, ConfigDict, Field, model_validator

UTC = timezone.utc
ZONE = ZoneInfo("America/Sao_Paulo")
TERMINAL = {"completed", "busy", "no-answer", "failed", "canceled"}
STATES = {"queued": 0, "initiated": 1, "ringing": 2, "in-progress": 3}


def instant():
    return datetime.now(UTC)


def iso(dt=None):
    return (dt or instant()).astimezone(UTC).isoformat(timespec="milliseconds")


def parse(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Informe data, hora e fuso horário explícitos.")
    return dt.astimezone(UTC)


def phone(value):
    if not isinstance(value, str) or not re.fullmatch(r"[+\d\s().-]{8,32}", value):
        raise ValueError("Informe um telefone válido com DDD; números internacionais precisam de +.")
    try:
        number = phonenumbers.parse(value, "BR")
        if number.extension or not phonenumbers.is_valid_number(number):
            raise ValueError()
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)
    except (phonenumbers.NumberParseException, ValueError):
        raise ValueError("Telefone inválido. Corrija o cadastro antes de ligar.") from None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Policy(Strict):
    timezone: str = "America/Sao_Paulo"
    windows: list[list[int]] = Field(default_factory=lambda: [[540, 720], [780, 1080]])
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    daily_attempts: int = Field(default=2, ge=1, le=5)
    weekly_attempts: int = Field(default=4, ge=1, le=10)
    ring_seconds: int = Field(default=30, ge=15, le=60)
    max_seconds: int = Field(default=300, ge=30, le=600)
    concurrent_calls: int = Field(default=1, ge=1, le=1)
    busy_retry_minutes: int = Field(default=30, ge=30, le=1440)
    no_answer_retry_minutes: int = Field(default=240, ge=240, le=10080)
    daily_calls: int = Field(default=20, ge=1, le=1000)
    retention_days: int = Field(default=90, ge=1, le=365)
    daily_budget_cents: int = Field(default=0, ge=0, le=10000000)
    reserve_per_call_cents: int = Field(default=0, ge=0, le=10000000)
    currency: str = "BRL"
    budget_basis: str = Field(default="", max_length=2000)
    budget_valid_until: str = ""
    exposure_verified: bool = False
    auto_classify: bool = False

    @model_validator(mode="after")
    def validate_policy(self):
        if self.timezone != "America/Sao_Paulo":
            raise ValueError("Esta instalação opera no fuso America/Sao_Paulo.")
        if self.auto_classify:
            raise ValueError("Classificação automática reservada para evolução futura; use revisão humana.")
        if not self.weekdays or sorted(set(self.weekdays)) != self.weekdays or any(d not in range(7) for d in self.weekdays):
            raise ValueError("Dias permitidos inválidos.")
        previous = -1
        for window in self.windows:
            if len(window) != 2 or not 0 <= window[0] < window[1] <= 1440 or window[0] < previous:
                raise ValueError("Janelas de discagem inválidas ou sobrepostas.")
            previous = window[1]
        if not self.windows or len(self.windows) > 4 or self.currency not in ("BRL", "USD"):
            raise ValueError("Confira as janelas e a moeda.")
        if self.budget_valid_until:
            parse(self.budget_valid_until)
        return self


def permitted(dt, policy):
    local = dt.astimezone(ZONE)
    minute = local.hour * 60 + local.minute
    return local.weekday() in policy.weekdays and any(a <= minute < b for a, b in policy.windows)


def next_window(dt, policy):
    local = dt.astimezone(ZONE)
    for days in range(15):
        day = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)
        if day.weekday() not in policy.weekdays:
            continue
        for start, end in policy.windows:
            lower, upper = day + timedelta(minutes=start), day + timedelta(minutes=end)
            candidate = max(local, lower)
            if candidate < upper:
                return candidate.astimezone(UTC)
    raise ValueError("Nenhuma janela de discagem disponível.")


def retry_at(dt, result, policy):
    if result == "busy":
        return next_window(dt + timedelta(minutes=policy.busy_retry_minutes), policy)
    # No answer / confirmed machine: next allowed period, never the current period.
    local = dt.astimezone(ZONE)
    minute = local.hour * 60 + local.minute
    period_end = dt
    for a, b in policy.windows:
        if a <= minute < b:
            period_end = local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=b)
    return next_window(max(dt + timedelta(minutes=policy.no_answer_retry_minutes), period_end), policy)


def day_start(dt):
    return dt.astimezone(ZONE).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def compact(text):
    import unicodedata
    return " ".join("".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c)).split())
