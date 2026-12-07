"""Weather and local date/time services."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime

from dex.app.configuration import DexConfig
from dex.security.secrets import SecretManager


class DateTimeService:
    """Reports local time and date using the operating system's timezone."""

    @staticmethod
    def current_time_text() -> str:
        now = datetime.now().astimezone()
        return f"Current local time is {now.strftime('%I:%M %p (%Z)')}."

    @staticmethod
    def current_date_text() -> str:
        now = datetime.now().astimezone()
        return f"Today is {now.strftime('%A, %B %d, %Y')}."


class WeatherService:
    """Fetches current weather or tomorrow's forecast via OpenWeatherMap or Open-Meteo."""

    def __init__(self, config: DexConfig, secrets: SecretManager) -> None:
        self._config = config
        self._secrets = secrets

    def get_weather(self, city: str = "", day: str = "today") -> str:
        target_city = city.strip() or self._config.shopping.preferred_city or "Bengaluru"
        api_key = self._secrets.get_secret("OPENWEATHER_API_KEY")
        if api_key:
            try:
                return self._query_openweather(target_city, api_key, day)
            except Exception:
                pass
        try:
            return self._query_open_meteo(target_city, day)
        except Exception as exc:
            return (
                f"Unable to fetch live weather for {target_city} right now ({exc}). "
                "Please check your internet connection."
            )

    @staticmethod
    def _query_openweather(city: str, api_key: str, day: str) -> str:
        q = urllib.parse.quote(city)
        endpoint = "forecast" if day == "tomorrow" else "weather"
        url = f"https://api.openweathermap.org/data/2.5/{endpoint}?q={q}&appid={api_key}&units=metric"
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if day == "tomorrow":
            items = data.get("list", [])
            slot = items[min(8, len(items) - 1)] if items else {}
            temp = slot.get("main", {}).get("temp", "?")
            desc = slot.get("weather", [{}])[0].get("description", "clear")
            return f"Tomorrow in {city}: {desc}, around {temp}°C."
        temp = data.get("main", {}).get("temp", "?")
        desc = data.get("weather", [{}])[0].get("description", "clear")
        return f"Weather in {city} today: {desc}, {temp}°C."

    @staticmethod
    def _query_open_meteo(city: str, day: str) -> str:
        geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=1"
        with urllib.request.urlopen(geo_url, timeout=8) as resp:
            geo = json.loads(resp.read().decode("utf-8"))
        results = geo.get("results", [])
        if not results:
            return f"Could not find location '{city}'."
        loc = results[0]
        lat, lon = loc["latitude"], loc["longitude"]
        resolved_name = loc.get("name", city)
        forecast_url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
            "&current=temperature_2m,precipitation_probability&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&timezone=auto"
        )
        with urllib.request.urlopen(forecast_url, timeout=8) as resp:
            wx = json.loads(resp.read().decode("utf-8"))
        if day == "tomorrow":
            daily = wx.get("daily", {})
            tmax = daily.get("temperature_2m_max", ["?", "?"])[1]
            tmin = daily.get("temperature_2m_min", ["?", "?"])[1]
            rain = daily.get("precipitation_probability_max", [0, 0])[1]
            rain_note = "Rain is likely" if rain >= 50 else "Low chance of rain"
            return f"Tomorrow in {resolved_name}: {tmin}°C–{tmax}°C, {rain}% rain probability ({rain_note})."
        cur = wx.get("current", {})
        temp = cur.get("temperature_2m", "?")
        return f"Current weather in {resolved_name}: {temp}°C."
