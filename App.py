#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, date
from pathlib import Path
from typing import Iterable, List
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://lenta.ru"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/123.0.0.0 Safari/537.36"
    )
}


@dataclass
class NewsItem:
    archive_date: str
    publish_time: str
    category: str
    title: str
    article_url: str
    source_page: str


def parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Парсер новостей Lenta.ru по диапазону дат. "
            "Собирает заголовок, время публикации, рубрику и ссылку."
        )
    )
    parser.add_argument(
        "--date-from",
        required=True,
        help="Начальная дата. Форматы: YYYY-MM-DD или MM-DD",
    )
    parser.add_argument(
        "--date-to",
        required=True,
        help="Конечная дата. Форматы: YYYY-MM-DD или MM-DD",
    )
    parser.add_argument(
        "--year",
        type=int,
        default=datetime.now().year,
        help="Год для формата MM-DD. По умолчанию текущий год.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=15,
        help="Максимум новостей в итоговом файле. По умолчанию 15.",
    )
    parser.add_argument(
        "--per-day",
        type=int,
        default=5,
        help="Сколько новостей брать с каждой даты. По умолчанию 5.",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=1,
        help=(
            "Параметр оставлен для совместимости со старым запуском. "
            "Для Lenta в этом прототипе не используется: одна дата = одна страница."
        ),
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=0.5,
        help="Пауза между запросами в секундах. По умолчанию 0.5.",
    )
    parser.add_argument(
        "--output-prefix",
        default="lenta_news",
        help="Префикс для имён выходных файлов.",
    )
    return parser.parse_args()


def parse_date(value: str, default_year: int) -> date:
    value = value.strip()

    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        pass

    normalized = value.replace(" ", "-")
    mm_dd = normalized.split("-")
    if len(mm_dd) == 2:
        month = int(mm_dd[0])
        day = int(mm_dd[1])
        return date(default_year, month, day)

    raise ValueError(
        f"Не удалось распознать дату '{value}'. Используй YYYY-MM-DD или MM-DD."
    )


def daterange(start_date: date, end_date: date) -> Iterable[date]:
    current = start_date
    while current <= end_date:
        yield current
        current += timedelta(days=1)


def build_day_url(day: date) -> str:
    return f"{BASE_URL}/{day.year:04d}/{day.month:02d}/{day.day:02d}/"


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_anchor_text(text: str) -> tuple[str, str, str]:
    text = clean_text(text)

    m = re.match(
        r"^(?P<title>.+?)\s+(?P<time>\d{2}:\d{2}),\s+\d{1,2}\s+[^\d\s]+\s+\d{4}(?:\s+(?P<category>.+))?$",
        text,
    )
    if m:
        return (
            clean_text(m.group("title")),
            m.group("time"),
            clean_text(m.group("category") or ""),
        )

    m = re.match(
        r"^(?P<title>.+?)\s+(?P<time>\d{2}:\d{2})(?:\s+(?P<category>.+))?$",
        text,
    )
    if m:
        return (
            clean_text(m.group("title")),
            m.group("time"),
            clean_text(m.group("category") or ""),
        )

    raise ValueError(f"Не удалось разобрать текст ссылки: {text}")


def is_candidate_news_link(full_url: str, text: str) -> bool:
    if not full_url.startswith("https://lenta.ru/news/"):
        return False

    text = clean_text(text)
    if len(text) < 15:
        return False

    return bool(re.search(r"\b\d{2}:\d{2}\b", text))


def fetch_html(session: requests.Session, url: str) -> str:
    response = session.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    return response.text


def parse_day_page(session: requests.Session, day: date, max_per_day: int) -> List[NewsItem]:
    url = build_day_url(day)
    archive_date = day.isoformat()
    print(f"[INFO] Парсим: {url}")

    html = fetch_html(session, url)
    soup = BeautifulSoup(html, "html.parser")

    items: List[NewsItem] = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        full_url = urljoin(BASE_URL, a["href"])
        raw_text = clean_text(a.get_text(" ", strip=True))

        if not is_candidate_news_link(full_url, raw_text):
            continue
        if full_url in seen_urls:
            continue

        try:
            title, publish_time, category = parse_anchor_text(raw_text)
        except ValueError:
            continue

        items.append(
            NewsItem(
                archive_date=archive_date,
                publish_time=publish_time,
                category=category,
                title=title,
                article_url=full_url,
                source_page=url,
            )
        )
        seen_urls.add(full_url)

        if len(items) >= max_per_day:
            break

    print(f"[INFO] Найдено новостей: {len(items)}")
    return items


def save_results(items: List[NewsItem], output_prefix: str) -> None:
    if not items:
        print("[WARN] Новости не собраны. Файлы не сохранены.")
        return

    df = pd.DataFrame([asdict(x) for x in items])
    csv_path = Path(f"{output_prefix}.csv")
    xlsx_path = Path(f"{output_prefix}.xlsx")

    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    df.to_excel(xlsx_path, index=False)

    print(f"[INFO] Сохранено записей: {len(df)}")
    print(f"[INFO] CSV:  {csv_path.resolve()}")
    print(f"[INFO] XLSX: {xlsx_path.resolve()}")


def main() -> int:
    args = parse_cli_args()

    try:
        date_from = parse_date(args.date_from, args.year)
        date_to = parse_date(args.date_to, args.year)
    except ValueError as exc:
        print(f"[ERROR] {exc}")
        return 1

    if date_from > date_to:
        print("[ERROR] date-from не может быть позже date-to")
        return 1
    if args.limit < 1:
        print("[ERROR] --limit должен быть >= 1")
        return 1
    if args.per_day < 1:
        print("[ERROR] --per-day должен быть >= 1")
        return 1
    if args.pages != 1:
        print("[INFO] Параметр --pages проигнорирован: для Lenta парсим по одной HTML-странице на дату.")

    session = requests.Session()
    all_items: List[NewsItem] = []
    seen_urls = set()

    for day in daterange(date_from, date_to):
        try:
            day_items = parse_day_page(session, day, max_per_day=args.per_day)
        except requests.HTTPError as exc:
            print(f"[WARN] HTTP ошибка для {build_day_url(day)}: {exc}")
            continue
        except requests.RequestException as exc:
            print(f"[WARN] Ошибка сети для {build_day_url(day)}: {exc}")
            continue

        for item in day_items:
            if item.article_url in seen_urls:
                continue
            all_items.append(item)
            seen_urls.add(item.article_url)
            if len(all_items) >= args.limit:
                break

        if len(all_items) >= args.limit:
            break

        time.sleep(args.pause)

    save_results(all_items[: args.limit], args.output_prefix)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
