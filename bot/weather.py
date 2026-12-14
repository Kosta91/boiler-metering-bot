"""Outdoor temperature lookup via the keyless Open-Meteo API."""

from __future__ import annotations

import asyncio
import logging
import time

import aiohttp

log = logging.getLogger(__name__)

API_URL = "https://api.open-meteo.com/v1/forecast"


class WeatherClient:
    def __init__(self, lat: float, lon: float, ttl: float = 600.0) -> None:
        self._params = {"latitude": lat, "longitude": lon, "current": "temperature_2m"}
        self._ttl = ttl
        self._cached: float | None = None
        self._cached_at = 0.0
        self._lock = asyncio.Lock()

    async def current_temp(self) -> float | None:
        """Return the current temperature in Celsius, or None if unavailable.

        A failed lookup must never block saving a load, so all errors are
        logged and swallowed.
        """
        async with self._lock:
            if self._cached is not None and time.monotonic() - self._cached_at < self._ttl:
                return self._cached
            try:
                timeout = aiohttp.ClientTimeout(total=8)
                async with aiohttp.ClientSession(timeout=timeout) as http:
                    async with http.get(API_URL, params=self._params) as resp:
                        resp.raise_for_status()
                        payload = await resp.json()
                temp = float(payload["current"]["temperature_2m"])
            except Exception as exc:  # noqa: BLE001 - network/format errors alike
                log.warning("Weather lookup failed: %r", exc)
                return None
            self._cached, self._cached_at = temp, time.monotonic()
            return temp
