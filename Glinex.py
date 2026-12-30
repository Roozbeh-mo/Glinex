# -*- coding: utf-8 -*-
"""
سامانه استخراج اطلاعات پروپوزال - نسخه ۲ (مستقل و کامل: GLiNER2 + گاردهای قوی)
================================================================================
- این فایل کاملاً مستقل است و به local_llm_glinter.py نیازی ندارد.
- هسته قواعد، رابط کاربری Tkinter، پرسش‌وپاسخ هوشمند و fallback نسخه ۱
  در همین فایل کپی شده است.
- تشخیص اصلی با GLiNER2 انجام می‌شود (extract_json + classify_text)
- گاردها خروجی مدل را اعتبارسنجی، پاک‌سازی و ساختاردهی می‌کنند
- در صورت خطا یا نبود مدل، تحلیل قاعده‌محور همین فایل استفاده می‌شود.
"""
import os
import re
import sys
import subprocess
from typing import Any


# ============================================================
# بخش ۱: هسته قواعد، توابع کمکی، پرسش‌وپاسخ و رابط کاربری نسخه ۱
# (برای استقلال کامل از local_llm_glinter.py در همین فایل کپی شده است)
# ============================================================

import json
import re
import os
import sys
import subprocess
import traceback
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, font as tkfont
from dataclasses import dataclass
from typing import Any, Optional


# ============================================================
# ۱) تنظیمات و داده‌های پایه
# ============================================================

APP_TITLE = "Local LLM"
APP_GEOMETRY = "1120x780"

# ارقام فارسی و عربی را به انگلیسی تبدیل می‌کنیم تا Regex ساده‌تر شود.
DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789"
)

# وضعیت هر فیلد:
# missing   یعنی چیزی پیدا نشده است.
# ambiguous یعنی چند برداشت یا چند مقدار محتمل وجود دارد.
# extracted یعنی برنامه مقداری پیدا کرده است.
# confirmed یعنی کاربر مقدار را تأیید یا اصلاح کرده است.
# user      یعنی مقدار را مستقیماً از کاربر گرفته‌ایم.
STATUS_LABELS = {
    "missing": "ناقص",
    "ambiguous": "مبهم",
    "extracted": "استخراج‌شده",
    "confirmed": "تأییدشده",
    "user": "ورودی کاربر",
}

FIELD_LABELS = {
    "project_type": "نوع پروژه",
    "budget": "بودجه (تومان)",
    "budget_type": "نوع بودجه",
    "duration": "مدت اجرای پروژه",
    "technologies": "فناوری‌ها",
    "payment_gateway": "درگاه پرداخت",
}

# ساختار هر فیلد علاوه بر مقدار، وضعیت و منبع را هم نگه می‌دارد.
# نگهداری source مهم است؛ کاربر باید بتواند ببیند برنامه از کجای متن
# به این نتیجه رسیده است.
@dataclass
class FieldResult:
    value: Any = None
    status: str = "missing"
    source: str = ""
    note: str = ""


def empty_proposal():
    """هر بار یک ساختار تمیز برای نتیجه تحلیل می‌سازد."""
    return {
        "project_type": FieldResult(),
        "budget": FieldResult(),
        "budget_type": FieldResult(),
        "duration": FieldResult(),
        "technologies": FieldResult(value=[]),
        "payment_gateway": FieldResult(),
    }


# ============================================================
# ۲) ابزارهای عمومی پردازش متن
# ============================================================

def normalize_text(text: str) -> str:
    """
    نرمال‌سازی اولیه متن فارسی.

    این تابع معنی جمله را تغییر نمی‌دهد؛ فقط شکل نوشتاری را یکسان می‌کند.
    مثلاً ي و ی را یکی می‌کند و اعداد فارسی را به انگلیسی تبدیل می‌کند.
    """
    if not text:
        return ""

    text = text.translate(DIGIT_TRANSLATION)

    replacements = {
        "ي": "ی",
        "ك": "ک",
        "ۀ": "ه",
        "ة": "ه",
        "\u200c": " ",  # نیم‌فاصله
        "\u200f": "",
        "\u200e": "",
        "،": ",",
        "؛": ";",
        "٫": ".",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    # چند فاصله پشت سر هم را به یک فاصله تبدیل می‌کنیم.
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def contains_any(text: str, phrases: list[str]) -> bool:
    """بررسی می‌کند آیا حداقل یکی از عبارت‌ها در متن وجود دارد."""
    return any(phrase in text for phrase in phrases)


def make_result(value=None, status="extracted", source="", note=""):
    """برای خواناتر شدن کد، ساخت نتیجه را در یک تابع جمع کرده‌ایم."""
    return FieldResult(
        value=value,
        status=status,
        source=source,
        note=note
    )


def format_money(value: Any) -> str:
    """عدد بودجه را با جداکننده هزارگان نمایش می‌دهد."""
    if isinstance(value, (int, float)):
        return f"{value:,.0f}"
    return str(value)


# ============================================================
# ۳) استخراج نوع پروژه
# ============================================================

PROJECT_PATTERNS = [
    (
        "فروشگاه اینترنتی",
        [
            "فروشگاه اینترنتی",
            "فروشگاه آنلاین",
            "فروش آنلاین",
            "خرید اینترنتی",
            "سایت فروشگاهی",
            "فروش محصولات آنلاین",
        ],
    ),
    (
        "سایت شرکتی",
        [
            "سایت شرکتی",
            "وب سایت شرکتی",
            "وبسایت شرکتی",
            "سایت معرفی شرکت",
            "معرفی شرکت",
        ],
    ),
    (
        "سیستم مدیریتی",
        [
            "سیستم مدیریت",
            "نرم افزار مدیریت",
            "سامانه مدیریت",
            "نرم افزار سازمانی",
        ],
    ),
    (
        "اپلیکیشن موبایل",
        [
            "اپلیکیشن موبایل",
            "اپ موبایل",
            "برنامه موبایل",
        ],
    ),
    (
        "وب‌سایت خبری",
        [
            "سایت خبری",
            "پایگاه خبری",
            "وب سایت خبری",
        ],
    ),
    (
        "وب‌سایت آموزشی",
        [
            "سایت آموزشی",
            "سامانه آموزشی",
            "پلتفرم آموزشی",
            "آموزش آنلاین",
        ],
    ),
]


def extract_project_type(text: str) -> FieldResult:
    """نوع پروژه را با واژه‌نامه مشخص‌شده تشخیص می‌دهد."""
    matches = []

    for project_name, keywords in PROJECT_PATTERNS:
        for keyword in keywords:
            if keyword in text:
                matches.append((project_name, keyword))

    # حذف تکرارها؛ ممکن است چند کلیدواژه یک نوع پروژه را نشان دهند.
    unique_types = {}
    for project_name, keyword in matches:
        unique_types.setdefault(project_name, keyword)

    if not unique_types:
        return make_result(
            status="missing",
            note="نوع پروژه از واژه‌های تعریف‌شده قابل تشخیص نبود."
        )

    if len(unique_types) > 1:
        return make_result(
            value=" / ".join(unique_types.keys()),
            status="ambiguous",
            source="، ".join(unique_types.values()),
            note="چند نوع پروژه در متن پیدا شد؛ باید مشخص شود پروژه دقیقاً چیست."
        )

    project_name, keyword = next(iter(unique_types.items()))

    return make_result(
        value=project_name,
        source=keyword
    )


# ============================================================
# ۴) استخراج بودجه
# ============================================================

# واحدها را به تومان تبدیل می‌کنیم.
MONEY_MULTIPLIERS = {
    "میلیارد": 1_000_000_000,
    "میلیون": 1_000_000,
    "هزار": 1_000,
    "": 1,
}

# عبارت‌های متداول مربوط به بودجه.
BUDGET_KEYWORDS = [
    "بودجه",
    "هزینه",
    "سرمایه",
    "مبلغ",
    "مبلغ قرارداد",
]

# الگوی عدد و واحد پول.
# واحد پول اختیاری است؛ نبود واحد باعث می‌شود مقدار مبهم تلقی شود.
MONEY_PATTERN = re.compile(
    r"(?<!\w)"
    r"(\d+(?:\.\d+)?)"
    r"\s*"
    r"(میلیارد|میلیون|هزار)?"
    r"\s*"
    r"(تومان|تومن|ریال)?"
)


def detect_budget_type(context: str) -> Optional[str]:
    """نوع بودجه را از عبارت‌های اطراف مبلغ تشخیص می‌دهد."""
    if contains_any(context, ["حداکثر", "تا سقف", "بیشتر از", "بیش از"]):
        return "سقف بودجه"

    if contains_any(context, ["حدود", "تقریبا", "تقریباً", "نزدیک به", "در حدود"]):
        return "تقریبی"

    if contains_any(context, ["قطعی", "ثابت", "دقیقاً", "دقیقا"]):
        return "قطعی"

    return None


def extract_budget(text: str) -> tuple[FieldResult, FieldResult]:
    """
    مبلغ را فقط در نزدیکی کلمات مرتبط با بودجه جست‌وجو می‌کند.

    اگر چند مبلغ در متن باشد، به‌جای انتخاب خودکار یکی از آن‌ها،
    فیلد را مبهم اعلام می‌کند.
    """
    candidates = []
    negative_phrases = [
        "بودجه نداریم",
        "بودجه ندارم",
        "بودجه مشخص نیست",
        "بودجه تعیین نشده",
        "فعلا بودجه نداریم",
        "فعلاً بودجه نداریم",
        "هزینه مشخص نیست",
    ]

    # ابتدا نفی را بررسی می‌کنیم تا «بودجه نداریم» به‌اشتباه مثبت نشود.
    if contains_any(text, negative_phrases):
        return (
            make_result("تعیین نشده", "user", "عبارت منفی مربوط به بودجه"),
            make_result("نامشخص", "user", "عبارت منفی مربوط به بودجه"),
        )

    # هر بار که کلیدواژه بودجه پیدا شد، فقط بخش کوتاهی بعد از آن را بررسی می‌کنیم.
    for keyword in BUDGET_KEYWORDS:
        start = 0

        while True:
            index = text.find(keyword, start)
            if index == -1:
                break

            # ۷۰ کاراکتر بعد از کلیدواژه را می‌خوانیم.
            # این محدودیت کمک می‌کند عددهای نامرتبطِ ادامه متن وارد بودجه نشوند.
            context = text[index:index + 75]

            # اگر به پایان جمله رسیدیم، همان‌جا متوقف می‌شویم.
            context = re.split(r"[؛;.!؟\n]", context)[0]

            for match in MONEY_PATTERN.finditer(context):
                raw_number = float(match.group(1))
                multiplier_name = match.group(2) or ""
                currency = match.group(3) or ""

                amount = raw_number * MONEY_MULTIPLIERS[multiplier_name]

                # اگر مبلغ ریالی بود، به تومان تبدیل می‌کنیم.
                if currency == "ریال":
                    amount /= 10

                amount = int(amount)

                # عبارت قبل از مبلغ هم در تشخیص نوع بودجه استفاده می‌شود.
                candidates.append({
                    "amount": amount,
                    "currency": currency,
                    "context": context,
                    "source": context[:100],
                    "budget_type": detect_budget_type(context),
                })

            start = index + len(keyword)

    # تکرار یک مبلغ در یک عبارت نباید چند گزینه جدا محسوب شود.
    unique = {}
    for item in candidates:
        key = (item["amount"], item["budget_type"])
        unique[key] = item

    candidates = list(unique.values())

    if not candidates:
        missing = make_result(
            status="missing",
            note="مبلغی در نزدیکی واژه‌های بودجه یا هزینه پیدا نشد."
        )
        missing_type = make_result(
            status="missing",
            note="نوع بودجه مشخص نیست."
        )
        return missing, missing_type

    if len(candidates) > 1:
        amounts = [format_money(item["amount"]) for item in candidates]
        source = " | ".join(item["source"] for item in candidates)

        return (
            make_result(
                value=" / ".join(amounts),
                status="ambiguous",
                source=source,
                note="چند مبلغ مرتبط با بودجه پیدا شد؛ کاربر باید مبلغ درست را انتخاب کند."
            ),
            make_result(
                status="ambiguous",
                source=source,
                note="به دلیل وجود چند مبلغ، نوع بودجه هم نیاز به بررسی دارد."
            ),
        )

    item = candidates[0]

    # نبود واحد پول به معنی نامعتبر بودن قطعی نیست؛ اما باید تأیید شود.
    budget_status = "extracted"
    budget_note = ""

    if not item["currency"] and not item["context"].strip().endswith("تومان"):
        budget_status = "ambiguous"
        budget_note = "واحد پول در متن مشخص نیست؛ فرض برنامه تومان است و باید بررسی شود."

    budget_type = item["budget_type"]

    budget_result = make_result(
        value=item["amount"],
        status=budget_status,
        source=item["source"],
        note=budget_note
    )

    if budget_type is None:
        type_result = make_result(
            status="missing",
            source=item["source"],
            note="مبلغ پیدا شد، اما قطعی یا تقریبی یا سقف بودن آن مشخص نیست."
        )
    else:
        type_result = make_result(
            value=budget_type,
            source=item["source"]
        )

    return budget_result, type_result


# ============================================================
# ۵) استخراج مدت اجرای پروژه
# ============================================================

DURATION_CONTEXTS = [
    "مدت پروژه",
    "مدت زمان پروژه",
    "مدت زمان",
    "زمان اجرا",
    "زمان انجام",
    "طول پروژه",
    "مدت اجرا",
    "تحویل پروژه",
    "زمان تحویل",
]


def extract_duration(text: str) -> FieldResult:
    """
    مدت را در کنار عبارت‌های مرتبط با اجرای پروژه جست‌وجو می‌کند.

    عبارت‌هایی مثل «۳ ماه سابقه» نباید مدت پروژه تلقی شوند.
    """
    candidates = []

    duration_pattern = re.compile(
        r"(\d+)\s*(روز|هفته|ماه|سال)"
    )

    for keyword in DURATION_CONTEXTS:
        start = 0

        while True:
            index = text.find(keyword, start)
            if index == -1:
                break

            context = text[index:index + 65]
            context = re.split(r"[؛;.!؟\n]", context)[0]

            match = duration_pattern.search(context)

            if match:
                candidates.append({
                    "value": int(match.group(1)),
                    "unit": match.group(2),
                    "source": context,
                })

            start = index + len(keyword)

    # حذف گزینه‌های تکراری.
    unique = {}
    for item in candidates:
        unique[(item["value"], item["unit"])] = item

    candidates = list(unique.values())

    if not candidates:
        return make_result(
            status="missing",
            note="مدت اجرای پروژه در متن مشخص نشده است."
        )

    if len(candidates) > 1:
        values = [
            f'{item["value"]} {item["unit"]}'
            for item in candidates
        ]
        return make_result(
            value=" / ".join(values),
            status="ambiguous",
            source=" | ".join(item["source"] for item in candidates),
            note="چند مدت متفاوت در متن پیدا شد."
        )

    item = candidates[0]

    return make_result(
        value=f'{item["value"]} {item["unit"]}',
        source=item["source"]
    )


# ============================================================
# ۶) استخراج فناوری‌ها
# ============================================================

# کلیدها مقدار استانداردی هستند که در خروجی JSON ذخیره می‌شوند.
TECHNOLOGIES = {
    "Python": ["python", "پایتون"],
    "Django": ["django", "جنگو"],
    "Laravel": ["laravel", "لاراول"],
    "PHP": ["php"],
    "React": ["react", "ری اکت", "ری‌اکت"],
    "Vue": ["vue", "ویو"],
    "Odoo": ["odoo", "اودو"],
    "WordPress": ["wordpress", "وردپرس"],
    "FastAPI": ["fastapi", "فست ای پی آی", "فست‌api"],
    "Flask": ["flask", "فلسک"],
    "PostgreSQL": ["postgresql", "postgres", "پستگرس"],
    "MySQL": ["mysql", "مای اس کیو ال"],
}


def extract_technologies(text: str) -> FieldResult:
    """فناوری‌های موجود در واژه‌نامه را پیدا می‌کند."""
    found = []
    sources = []

    for technology, aliases in TECHNOLOGIES.items():
        for alias in aliases:
            # برای عبارت‌های انگلیسی، مرز کلمه را رعایت می‌کنیم
            # تا مثلاً php از یک کلمه بزرگ‌تر اشتباه استخراج نشود.
            if re.fullmatch(r"[a-zA-Z0-9]+", alias):
                pattern = rf"(?<![a-zA-Z0-9]){re.escape(alias)}(?![a-zA-Z0-9])"
                matched = re.search(pattern, text, flags=re.IGNORECASE)
            else:
                matched = re.search(re.escape(alias), text)

            if matched:
                found.append(technology)
                sources.append(matched.group(0))
                break

    if not found:
        return make_result(
            value=[],
            status="missing",
            note="هیچ فناوری شناخته‌شده‌ای از فهرست فعلی پیدا نشد."
        )

    return make_result(
        value=sorted(set(found)),
        source="، ".join(sources)
    )


# ============================================================
# ۷) تشخیص نیاز به درگاه پرداخت
# ============================================================

GATEWAY_NEGATIVE = [
    "درگاه پرداخت نیاز ندارم",
    "نیازی به درگاه پرداخت ندارم",
    "نیازی به درگاه پرداخت نیست",
    "بدون درگاه پرداخت",
    "درگاه پرداخت نمی خواهم",
    "درگاه پرداخت نمیخواهم",
    "پرداخت آنلاین نمی خواهم",
    "پرداخت آنلاین نمیخواهم",
]

GATEWAY_POSITIVE = [
    "درگاه پرداخت نیاز دارم",
    "نیاز به درگاه پرداخت دارم",
    "درگاه پرداخت داشته باشد",
    "درگاه بانکی می خواهم",
    "درگاه بانکی میخواهم",
    "پرداخت آنلاین می خواهم",
    "پرداخت آنلاین میخواهم",
    "امکان پرداخت آنلاین",
]


def extract_payment_gateway(text: str) -> FieldResult:
    """
    ابتدا عبارت‌های منفی را بررسی می‌کنیم.
    این ترتیب مهم است؛ چون ممکن است عبارت «درگاه پرداخت» در هر دو حالت باشد.
    """
    if contains_any(text, GATEWAY_NEGATIVE):
        return make_result(
            value=False,
            source="عبارت منفی مربوط به درگاه پرداخت"
        )

    if contains_any(text, GATEWAY_POSITIVE):
        return make_result(
            value=True,
            source="عبارت مثبت مربوط به درگاه پرداخت"
        )

    return make_result(
        status="missing",
        note="نیاز یا عدم نیاز به درگاه پرداخت مشخص نشده است."
    )


# ============================================================
# ۸) موتور تحلیل
# ============================================================

def analyze_description(description: str) -> dict:
    """
    متن را دریافت می‌کند و برای تمام فیلدها نتیجه می‌سازد.
    این تابع هیچ پنجره گرافیکی ندارد و جدا از Tkinter قابل تست است.
    """
    text = normalize_text(description)

    result = empty_proposal()

    result["project_type"] = extract_project_type(text)

    budget_result, budget_type_result = extract_budget(text)
    result["budget"] = budget_result
    result["budget_type"] = budget_type_result

    result["duration"] = extract_duration(text)
    result["technologies"] = extract_technologies(text)
    result["payment_gateway"] = extract_payment_gateway(text)

    return result


# ============================================================
# ۹) تبدیل مقدارها برای نمایش و ذخیره
# ============================================================

def value_for_display(field_name: str, value: Any) -> str:
    """مقدار داخلی را به متن قابل نمایش در جدول تبدیل می‌کند."""
    if value is None:
        return "—"

    if field_name == "budget" and isinstance(value, (int, float)):
        return format_money(value)

    if field_name == "technologies":
        return "، ".join(value) if value else "—"

    if field_name == "payment_gateway":
        return "بله" if value is True else "خیر" if value is False else "—"

    return str(value)


def result_to_json_dict(results: dict) -> dict:
    """
    ساختار داخلی FieldResult را به دیکشنری ساده تبدیل می‌کند.
    اطلاعات وضعیت و منبع هم نگه داشته می‌شوند تا قابل ممیزی باشند.
    """
    output = {}

    for field_name, result in results.items():
        output[field_name] = {
            "value": result.value,
            "status": result.status,
            "source": result.source,
            "note": result.note,
        }

    return output


# ============================================================
# انتخاب فونت مناسب برای فارسی
# ============================================================

FONT_PATH = r"C:\Users\Probook\Downloads\danata_font_switcher (2)\danata_font_switcher\static\src\fonts\Vazir.ttf"


def load_custom_font():
    """فونت را فقط برای همین برنامه بارگذاری می‌کند (ویندوز)."""
    here = os.path.dirname(os.path.abspath(__file__))
    downloads = os.path.join(os.path.expanduser("~"), "Downloads")
    candidates = (
        os.path.join(here, "Vazir.ttf"),
        os.path.join(here, "fonts", "Vazir.ttf"),
        FONT_PATH,
        os.path.join(downloads, "vazir-font-v16.1.0",
                     "vazir-font-v16.1.0", "Vazir.ttf"),
    )
    for path in candidates:
        if os.name == "nt" and os.path.exists(path):
            import ctypes
            ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)
            return


def choose_persian_font(root):
    available = set(tkfont.families(root))
    for family in ("Vazir", "Vazirmatn", "Tahoma", "Noto Naskh Arabic", "Arial"):
        if family in available:
            return family
    return "TkDefaultFont"


# ============================================================
# ۱۰) رابط گرافیکی چت
# ============================================================

QUESTIONS = {
    "project_type": "نوع پروژه چیست؟",
    "budget": "بودجه چند تومان است؟ (مثلاً ۵۰ میلیون، یا «نامشخص»)",
    "budget_type": "بودجه قطعی است، تقریبی، سقف یا نامشخص؟",
    "duration": "مدت اجرای پروژه چقدر است؟ (مثلاً ۳ ماه)",
    "technologies": "چه فناوری‌هایی مدنظر است؟ با کاما جدا کنید.",
    "payment_gateway": "درگاه پرداخت لازم است؟ (بله یا خیر)",
}

BG, USER_BG, BOT_BG, ACCENT = "#cfdfc8", "#effdde", "#ffffff", "#517da2"

# نام ستون، نوع داده و کلید هر فیلد در دیتابیس
DB_SCHEMA = [
    ("description", "TEXT"),
    ("project_type", "VARCHAR(100)"),
    ("budget", "BIGINT"),
    ("budget_type", "VARCHAR(30)"),
    ("duration", "VARCHAR(30)"),
    ("technologies", "JSON"),
    ("payment_gateway", "BOOLEAN"),
    ("confirmed", "BOOLEAN"),
]


YES_WORDS = {
    "بله", "بلی", "آری", "اری", "اره", "آره", "درسته", "درست", "درست است",
    "تایید", "تأیید", "تایید می کنم", "تأیید می کنم", "اوکی", "اوکیه", "ok",
    "okay", "yes", "y", "حتما", "حتماً", "قبول", "موافقم", "صحیحه", "صحیح است",
    "همینه", "همین درسته", "درسته", "بله درسته", "باشه",
}
NO_WORDS = {
    "خیر", "نه", "نخیر", "نه خیر", "درست نیست", "غلط", "غلطه", "اشتباه",
    "اشتباهه", "اشتباه است", "no", "n", "ن", "اصلاحش می کنم", "اصلاح می کنم",
    "عوضش کن", "عوضش می کنم", "تغییرش بده", "درستش می کنم", "درستش کن",
}
TECH_STOPWORDS = {
    "باشه", "باشن", "باشد", "است", "هست", "کن", "کنیم", "کنه", "بشه", "شه",
    "مدنظر", "استفاده", "را", "رو", "هم", "لطفا", "لطفاً", "و", "با", "بذار",
    "بذارید", "اضافه", "فقط", "این", "ها", "فناوری", "فناوری ها", "فناوریها",
    "تکنولوژی", "تکنولوژی ها", "نه", "بله", "خیر",
}


def parse_yes_no(text: str):
    """اگر متن فقط پاسخ بله/خیر باشد True/False وگرنه None برمی‌گرداند."""
    prefix, rest = split_leading_yes_no(text)
    if prefix is None:
        return None
    if not rest:
        return prefix
    rest_clean = _clean_command(rest)
    words = rest_clean.split()
    if not words:
        return prefix
    if prefix is True and (rest_clean in YES_WORDS
                           or all(w in YES_WORDS for w in words)):
        return True
    if prefix is False and (rest_clean in NO_WORDS
                            or all(w in NO_WORDS for w in words)):
        return False
    return None


def split_leading_yes_no(text: str):
    """(بله/خیر بودن ابتدای متن یا None، ادامه متن)."""
    norm = normalize_text(text)
    clean = re.sub(r"^[.,!؟?;:،؛\s]+", "", norm).lower()
    if not clean:
        return None, ""
    for phrase in sorted(YES_WORDS | NO_WORDS, key=len, reverse=True):
        if not phrase:
            continue
        if clean == phrase:
            return (phrase in YES_WORDS), ""
        if clean.startswith(phrase) and clean[len(phrase)] in " ,;:،؛.!؟?":
            return (phrase in YES_WORDS), clean[len(phrase):].lstrip(" ,;:،؛.!؟?")
    return None, norm.strip()


def _clean_command(text: str) -> str:
    norm = normalize_text(text)
    norm = re.sub(r"[.,!؟?;:،؛]+", " ", norm)
    return re.sub(r"\s+", " ", norm).strip().lower()


def project_type_from_text(text: str):
    """همه دسته‌های پروژه‌ای که در متن به آن‌ها اشاره شده است."""
    norm = normalize_text(text)
    found = []
    for name, keywords in PROJECT_PATTERNS:
        if (normalize_text(name) in norm
                or any(normalize_text(keyword) in norm for keyword in keywords)):
            found.append(name)
    return list(dict.fromkeys(found))


# ---------- کمک‌تابع‌های پاسخ‌های آزاد و ویرایش فناوری‌ها ----------

@dataclass
class TechEdit:
    """تغییر فناوری‌ها: جایگزینی کامل، افزودن و حذف."""
    replace: Optional[list] = None
    add: list = None
    remove: list = None

    def __post_init__(self):
        self.add = list(self.add or [])
        self.remove = list(self.remove or [])

    def is_empty(self):
        return self.replace is None and not self.add and not self.remove


def _tech_alias_map():
    mapping = {}
    for alias, name in TECH_NAMES.items():
        key = normalize_text(str(alias)).lower().strip()
        if key:
            mapping[key] = name
    for tech, aliases in TECHNOLOGIES.items():
        mapping.setdefault(normalize_text(tech).lower(), tech)
        for alias in aliases:
            key = normalize_text(alias).lower().strip()
            if key:
                mapping[key] = tech
    return mapping


def scan_technologies(text: str):
    """فناوری‌های موجود در متن را با موقعیت برمی‌گرداند (عبارت بلندتر اولویت دارد)."""
    low = normalize_text(text).lower()
    mapping = _tech_alias_map()
    found, taken = [], []
    for alias in sorted(mapping, key=len, reverse=True):
        if not alias:
            continue
        if re.search(r"[a-z0-9]", alias):
            pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        else:
            pattern = re.escape(alias)
        for match in re.finditer(pattern, low):
            start, end = match.span()
            if any(start < e and end > s for s, e in taken):
                continue
            taken.append((start, end))
            found.append((start, end, mapping[alias]))
    return sorted(found, key=lambda item: item[0])


def mentioned_technologies(text: str):
    names = []
    for _, _, name in scan_technologies(text):
        if name not in names:
            names.append(name)
    return names


_TECH_FILLER_PHRASES = [
    "فناوری ها", "تکنولوژی ها", "فناوریها", "تکنولوژیها", "فناوری", "تکنولوژی",
    "استک", "اضافه اش کن", "اضافه اش کنید", "اضافه کن", "اضافه کنید",
    "اضافه بشه", "اضافه شود", "اضافه", "حذف کن", "حذف کنید", "حذف بشه",
    "حذف شود", "حذف", "بردارید", "بردار", "نگیر", "نمی خواهیم", "نمیخواهیم",
    "نمی خوایم", "نمیخوایم", "نمی خواهم", "نمیخواهم", "نمی خوام", "نمیخوام",
    "نمی خوای", "نمیخوای", "نخواهیم", "نخواه", "نیاز نداریم", "نیاز ندارم",
    "نیاز نداره", "نیاز ندارد", "بدون", "نباشه", "نباشند", "نباشد",
    "استفاده می کنیم", "استفاده کنیم", "استفاده بشه", "استفاده شود", "استفاده",
    "می خواهیم", "میخواهیم", "می خوایم", "میخوایم", "می خواهم", "میخواهم",
    "می خوام", "میخوام", "می خوای", "میخوای", "بذارید", "بذار", "بزار",
    "بگذارید", "بگذار", "باشه", "باشن", "باشد", "بشه", "بشود", "هست", "است",
    "لطفا", "لطفاً", "مدنظر", "فقط", "همین", "این", "ها", "را", "رو", "هم",
    "از", "با", "و", "به جای", "بهجای", "جاش", "عوض", "تبدیل", "به", "کن",
    "کنیم", "کنید", "بکن", "بعدی", "قبلی", "درسته", "بله", "آره", "اره",
    "نه", "خیر",
]


def _strip_tech_fillers(text: str):
    value = normalize_text(text)
    for phrase in sorted(_TECH_FILLER_PHRASES, key=len, reverse=True):
        value = re.sub(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", " ", value)
    value = re.sub(r"[.,!؟?;:،؛+/|]+", " ", value)
    return re.sub(r"\s+", " ", value).strip(" -")


def parse_technology_answer(text: str):
    """پاسخ آزاد فناوری‌ها را به فهرست استاندارد تبدیل می‌کند."""
    raw = normalize_text(text)
    parts = re.split(r"[,;،؛/|\n+]|(?<=\s)و(?=\s)", raw)
    items = []
    for part in parts:
        part = part.strip(" .،؛")
        if not part:
            continue
        low = part.lower()
        negative = any(w in low for w in (
            "نمی خواه", "نمیخواه", "نمی خوام", "نمیخوام", "نخواه", "حذف",
            "بدون", "نباشه", "نباشد", "نیاز ندار", "نگیر"))
        negative = negative or bool(re.search(r"(^|\s)نه(\s|$)", low))
        if negative:
            continue
        techs = mentioned_technologies(part)
        if techs:
            for tech in techs:
                if tech not in items:
                    items.append(tech)
            continue
        cleaned = _strip_tech_fillers(part)
        if cleaned and cleaned != "نامشخص" and len(cleaned) <= 40:
            if cleaned not in items:
                items.append(cleaned)
    return items or None


def _strip_project_answer(text: str):
    """«نوع پروژه»، «همون» و فعل‌های پایانی را از پاسخ پروژه حذف می‌کند."""
    value = normalize_text(text).strip(" .!؟?;:،؛")
    prefixes = ("نوع پروژه", "پروژه", "همون", "همان", "همین", "یه", "یک",
                "لطفا", "لطفاً")
    changed = True
    while changed and value:
        changed = False
        for prefix in prefixes:
            if value == prefix:
                return ""
            if value.startswith(prefix + " "):
                value = value[len(prefix):].strip()
                changed = True
    suffixes = ("باشه", "باشد", "است", "هست", "بشه", "کن", "کنیم",
                "انتخاب کن", "رو انتخاب کن", "را انتخاب کن", "می خوام",
                "میخوام", "می خواهیم", "میخواهیم")
    changed = True
    while changed and value:
        changed = False
        for suffix in suffixes:
            if value == suffix:
                return ""
            if value.endswith(" " + suffix):
                value = value[:-len(suffix)].strip()
                changed = True
    return value


def parse_project_answer(text: str):
    """پاسخ نوع پروژه: دسته استاندارد یا عنوان آزاد غیرخالی."""
    norm = normalize_text(text)
    if norm.lower() in YES_WORDS or norm.lower() in NO_WORDS:
        return None
    cats = project_type_from_text(norm)
    if len(cats) == 1:
        return cats[0]
    if len(cats) > 1:
        return None
    value = _strip_project_answer(norm)
    if not value or value in ("نامشخص", "چی", "چیه", "چیست", "کدام", "درسته",
                              "درست است", "عوض", "تغییر", "ویرایش", "اصلاح"):
        return None
    if (re.search(r"\d", value)
            or any(word in value for word in ("میلیون", "میلیارد", "تومان",
                                               "ریال", "لازم نیست", "نیاز نیست"))):
        return None
    return value


def _parse_basic(field_name: str, text: str):
    """پاسخ کاربر را به نوع مناسب تبدیل می‌کند؛ None یعنی نامعتبر."""
    answer = normalize_text(text)
    if not answer:
        return None

    if field_name == "budget":
        cleaned = re.sub(r"(?<=\d),(?=\d)", "", answer)
        match = MONEY_PATTERN.search(cleaned)
        if not match:
            return "نامشخص" if answer == "نامشخص" else None
        amount = float(match.group(1)) * MONEY_MULTIPLIERS[match.group(2) or ""]
        if match.group(3) == "ریال":
            amount /= 10
        return int(amount)

    if field_name == "technologies":
        return parse_technology_answer(answer)

    if field_name == "payment_gateway":
        yn = parse_yes_no(answer)
        if yn is not None:
            return yn
        low = normalize_text(answer)
        if re.search(
                r"نیاز (نداریم|ندارد|ندارم|نیست)|نیازی (نیست|نداریم|ندارم|ندارد)|"
                r"لازم (نیست|نباشد|ندارد|نداریم)|الزامی نیست|اجباری نیست|"
                r"نمی ?(خواه|خوام|خواهیم|خوایم|خواهد)|بدون (درگاه|پرداخت)|"
                r"نداشته باش|نداریم|ندارد|در کار نیست|منتفی|حذف|نباشد|نباشه|نیست", low):
            return False
        if re.search(
                r"نیاز (داریم|دارم|دارد|است|هست)|لازم (است|داریم|دارم|هست|داره|باشه|بشه|ه)|"
                r"الزامی|اجباری|باید|داشته باش|حتما|حتماً|ضروری|"
                r"می ?(خواه|خوام|خواهیم|خوایم|خواهد)|درخواست|اضافه|"
                r"(?<!\w)(داریم|دارد|داره|هست|لازمه)(?!\w)", low):
            return True
        return None

    if field_name == "budget_type" and answer == "سقف":
        return "سقف بودجه"

    return answer


# ============================================================
# تحلیل با GLiNER2 در کنار قاعده‌ها
# ============================================================

# ------------------------------------------------------------
# پیدا کردن خودکار مدل GLiNER2 و پایتونِ دارای gliner2
# (مسیرهای سیستم قبلی به‌عنوان گزینه‌های جایگزین حفظ شده‌اند)
# ------------------------------------------------------------

MODEL_REPO_ID = "fastino/gliner2.5-multi-v1"
MODEL_CACHE_DIRNAME = "models--fastino--gliner2.5-multi-v1"

# مسیرهای قدیمی روی سیستم قبلی
LEGACY_MODEL_PATH = (
    r"D:\models--fastino--gliner2.5-multi-v1"
    r"\snapshots\7b005274e82da37dcf1f5fd9d6a2ef413c6a004c"
)
LEGACY_VENV_PYTHON = r"D:\AI-Environment\GLiNER2\venv\Scripts\python.exe"


def _model_snapshot_in(path):
    """اگر پوشه حاوی یک نسخه کامل مدل باشد، مسیر همان نسخه برگردانده می‌شود."""
    if not path or not os.path.isdir(path):
        return None
    if os.path.isfile(os.path.join(path, "config.json")):
        return path
    snapshots = os.path.join(path, "snapshots")
    if not os.path.isdir(snapshots):
        return None
    names = []
    try:
        with open(os.path.join(path, "refs", "main"), encoding="utf-8") as file:
            names.append(file.read().strip())
    except OSError:
        pass
    try:
        names += sorted(os.listdir(snapshots), reverse=True)
    except OSError:
        pass
    for name in names:
        snapshot = os.path.join(snapshots, name)
        if name and os.path.isfile(os.path.join(snapshot, "config.json")):
            return snapshot
    return None


def find_local_model_path():
    """جست‌وجوی مدل GLiNER2 در کنار برنامه، کش HuggingFace و مسیرهای رایج."""
    here = os.path.dirname(os.path.abspath(__file__))
    home = os.path.expanduser("~")
    hf_home = os.environ.get("HF_HOME") or os.path.join(home, ".cache", "huggingface")
    hf_hub = os.environ.get("HUGGINGFACE_HUB_CACHE") or os.path.join(hf_home, "hub")
    candidates = [
        os.path.join(here, MODEL_CACHE_DIRNAME),
        os.path.join(here, "models", MODEL_CACHE_DIRNAME),
        os.path.join(hf_hub, MODEL_CACHE_DIRNAME),
        os.path.join(hf_home, MODEL_CACHE_DIRNAME),
        os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub",
                     MODEL_CACHE_DIRNAME),
        os.path.join("D:\\", MODEL_CACHE_DIRNAME),
        LEGACY_MODEL_PATH,
    ]
    for candidate in candidates:
        snapshot = _model_snapshot_in(candidate)
        if snapshot:
            return snapshot
    return None


def find_gliner_python():
    """اولین پایتونی که gliner2 در آن نصب است را پیدا می‌کند."""
    candidates = []
    if os.environ.get("GLINER2_PYTHON"):
        candidates.append(os.environ["GLINER2_PYTHON"])
    candidates.append(LEGACY_VENV_PYTHON)
    local_app = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local")
    for version in ("312", "313", "311", "310"):
        candidates.append(os.path.join(
            local_app, "Programs", "Python", f"Python{version}", "python.exe"))
        candidates.append(os.path.join("C:\\", f"Python{version}", "python.exe"))
    candidates.append(sys.executable)
    seen = set()
    probe = "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('gliner2') else 1)"
    for candidate in candidates:
        if not candidate or candidate.lower() in seen:
            continue
        seen.add(candidate.lower())
        if not os.path.isfile(candidate):
            continue
        try:
            result = subprocess.run(
                [candidate, "-c", probe], capture_output=True, timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ok = result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            return candidate
    return None


# اگر GLINER2_MODEL ست شده باشد همان استفاده می‌شود؛ وگرنه مدل محلی پیدا می‌شود
# و در نهایت نام مدل روی HuggingFace قرار می‌گیرد.
if os.environ.get("GLINER2_MODEL"):
    MODEL_ID = os.environ["GLINER2_MODEL"]
else:
    LOCAL_MODEL_PATH = find_local_model_path()
    MODEL_ID = LOCAL_MODEL_PATH or MODEL_REPO_ID

# پایتونی که gliner2 در آن نصب است (برای اجرای مجدد خودکار در صورت نیاز).
VENV_PYTHON = find_gliner_python() or LEGACY_VENV_PYTHON


# اسکیمای ساختاریافته: برچسب‌ها به انگلیسی برای مدل، توصیف‌ها فارسی.
GLINER_SCHEMA = {
    "proposal": [
        "project_type::str::نوع پروژه مثل فروشگاه اینترنتی، سایت شرکتی، اپلیکیشن موبایل، سایت آموزشی",
        "budget::str::مبلغ بودجه پروژه با واحد پول مثل ۵۰ میلیون تومان",
        "budget_type::[قطعی|تقریبی|سقف]::str::قطعی یا تقریبی یا سقف بودن بودجه",
        "duration::str::مدت اجرای پروژه مثل ۳ ماه",
        "technologies::list::فناوری‌ها و زبان‌های برنامه‌نویسی مثل پایتون، جنگو، لاراول",
        "payment_gateway::[بله|خیر]::str::نیاز یا عدم نیاز به درگاه پرداخت",
    ]
}


class GlinerAnalyzer:
    """بارگذاری مدل GLiNER2 و استخراج فیلدهای پروپوزال از متن فارسی."""

    def __init__(self, model_id: str = MODEL_ID):
        self.model_id = model_id
        self.model = None
        self.error = None

    def load(self):
        use_local = os.path.isdir(self.model_id)
        if use_local:
            # مدل محلی است؛ هیچ درخواستی به اینترنت فرستاده نشود.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        from gliner2 import AutoExtractor  # نیازمند gliner2[local]
        self.model = AutoExtractor.from_pretrained(
            self.model_id, local_files_only=use_local)

    def extract(self, text: str) -> dict:
        results = empty_proposal()
        if self.model is None:
            return results

        labels = {"نوع پروژه": "project_type", "مبلغ بودجه": "budget",
                  "مدت اجرا": "duration", "فناوری": "technologies"}
        raw = self.model.extract_entities(
            text, list(labels), include_confidence=True, threshold=0.5)

        for label, name in labels.items():
            items = raw.get("entities", {}).get(label) or []
            if not items:
                continue
            if name == "technologies":
                value = [item["text"] for item in items]
            else:
                best = max(items, key=lambda item: item["confidence"])["text"]
                value = best if name == "project_type" else parse_answer(name, best)
            if value is None:
                continue
            results[name] = make_result(value, "extracted", "GLiNER2")
            if name != "technologies" and max(i["confidence"] for i in items) < 0.7:
                unsure(results, name, value, f"از {FIELD_LABELS[name]} مطمئن نیستم: "
                       f"{value_for_display(name, value)}. درست است؟")
        return results


def merge_results(text, rules, model):
    """قاعده‌ها اولویت دارند؛ GLiNER2 جاهای خالی را پر می‌کند."""
    clean = normalize_text(text)
    for name, found in model.items():
        rule = rules[name]
        if found.value in (None, "", []):
            continue
        if name == "technologies" and rule.value:
            known = {item.lower() for item in rule.value}
            rule.value = rule.value + [t for t in found.value if t.lower() not in known]
            continue
        if rule.status != "missing":  # مقدار قاعده‌ها یا ابهام حفظ می‌شود
            continue
        if name == "budget" and not isinstance(found.value, int):
            continue
        # جلوگیری از حدس زدن چیزی که در متن حرفی از آن نیست
        if name == "payment_gateway" and not any(w in clean for w in ("پرداخت", "درگاه")):
            continue
        if name == "budget_type" and "بودجه" not in clean:
            continue
        rules[name] = found
    return rules


TECH_NAMES = {"php": "PHP", "پی اچ پی": "PHP", "جنگو": "Django", "django": "Django", "پایتون": "Python",
              "python": "Python", "لاراول": "Laravel", "laravel": "Laravel",
              "ری اکت": "React", "react": "React", "پستگرس": "PostgreSQL",
              "postgresql": "PostgreSQL", "اودو": "Odoo", "odoo": "Odoo",
              "ویو": "Vue", "vue": "Vue", "vue.js": "Vue", "vuejs": "Vue", "vue.js": "Vue", "vuejs": "Vue", "وردپرس": "WordPress",
              "wordpress": "WordPress"}

NEGATION = re.compile(r"(لازم|نیاز) (نیست|نداریم|ندارم)|نیازی (نیست|نداریم|ندارم)"
                      r"|نیازی? به [^,]{0,30}?(نیست|نداریم|ندارم)"
                      r"|نمی ?(خواه|خوام)|بدون (درگاه|پرداخت)")


def refine_results(text, results):
    """با توجه به جمله‌ای که هر کلمه در آن آمده، نتیجه را اصلاح می‌کند."""
    sentences = re.split(r"[!?؟;\n]|\.(?![\da-zA-Z])", normalize_text(text))

    # مبلغی که در جمله «بودجه» آمده، بودجه است؛ نه هزینه‌های دیگر
    budget_sentences = [part for x in sentences
                        for part in re.split(r" و | ولی | اما |,(?!\d)", x)
                        if "بودجه" in part]
    amounts = []
    for sentence in budget_sentences:
        for match in MONEY_PATTERN.finditer(sentence.replace(",", "")):
            if match.group(2) or match.group(3):
                amounts.append((parse_answer("budget", match.group(0)), sentence))
    if len(amounts) == 1:
        value, sentence = amounts[0]
        source = "جمله مربوط به بودجه"
        results["budget"] = make_result(value, "extracted", source)
        for words, kind in ((("سقف", "حداکثر"), "سقف بودجه"),
                            (("حدود", "تقریب"), "تقریبی"),
                            (("قطعی",), "قطعی")):
            if any(word in sentence for word in words):
                results["budget_type"] = make_result(kind, "extracted", source)
                break

    if any("قطعی" in x for x in budget_sentences):
        results["budget_type"] = make_result("قطعی", "extracted", "جمله مربوط به بودجه")

    # نفی درگاه پرداخت بر حدس مدل اولویت دارد
    for sentence in sentences:
        if not any(w in sentence for w in ("درگاه پرداخت", "پرداخت آنلاین",
                                           "پرداخت اینترنتی")):
            continue
        if NEGATION.search(sentence) or re.search(r"نداشته باشد|نباشد", sentence):
            results["payment_gateway"] = make_result(False, "extracted", "نفی در متن")
        elif re.search(r"الزامی|اجباری|باید|داشته باش|حتما|باشد|باشه|الزامی|ضروری|لازم (است|داریم|دارم)|نیاز (است|داریم|دارم)"
                       r"|می ?(خواهم|خواهیم|خوام|خوایم)", sentence):
            results["payment_gateway"] = make_result(True, "extracted", "درخواست در متن")

    # مدتی که کنار «مدت» یا «تحویل» آمده، مدت پروژه است؛ نه زمان‌های دیگر
    durations = []
    for sentence in sentences:
        for part in re.split(r",| ولی | اما ", sentence):
            if any(w in part for w in ("مدت", "تحویل", "اجرای کامل", "اجرای پروژه")):
                value = parse_answer("duration", part)
                if value and value != "نامشخص":
                    durations.append(value)
    if len(durations) == 1:
        results["duration"] = make_result(durations[0], "extracted", "جمله مربوط به تحویل")
        results["duration"].from_delivery = True

    # پروژه‌ای که «قبلاً» داشته‌اند، درخواست فعلی نیست
    current = [x for x in sentences if "قبلا" not in x]
    if len(current) < len(sentences):
        found = analyze_description(". ".join(current))["project_type"]
        if found.status == "extracted":
            results["project_type"] = found

    # «۴ ماهه» همان «۴ ماه» است
    if results["duration"].value:
        results["duration"].value = re.sub(r"(ماه|هفته|روز|سال)ه$", r"\1",
                                           results["duration"].value)

    # یکی کردن نام‌های تکراری فناوری
    technologies = results["technologies"].value
    if technologies:
        results["technologies"].value = list(dict.fromkeys(
            TECH_NAMES.get(normalize_text(t).lower(), t.strip()) for t in technologies))
        # فناوری‌ای که رد شده («وردپرس نمی‌خواهیم») حذف می‌شود
        rejected = set()
        for sentence in sentences:
            for part in re.split(r",| ولی | اما | و (?=نیاز)", sentence):
                if re.search(r"نمی ?(خواه|خوام|خوایم)|نباشد|نباشه|(^| )بدون "
                             r"|(تمایلی|نیازی|قصد).*ندار", part):
                    rejected.update(name for word, name in TECH_NAMES.items()
                                    if re.search(rf"(?<!\w){re.escape(word)}(?!\w)",
                                                 part.lower()))
        results["technologies"].value = [
            t for t in results["technologies"].value if t not in rejected]
        results["technologies"].rejected = sorted(rejected)
    return results


# ============================================================
# موارد گنگ: به‌جای حدس زدن، پرسیده می‌شوند
# ============================================================

PAST = re.compile(r"قبلی|قبلا|قبلنا|پارسال|دفعه (قبل|پیش)|پیش از این|سابقا|مدتی پیش|(سال|ماه) پیش")
HEDGE = re.compile(r"شاید|احتمالا|مطمئن نیست|تصمیم نگرفت|ممکن(ه| است)| یا ")


def unsure(results, name, value, note):
    result = make_result(None if name == "payment_gateway" else value,
                         "ambiguous", "نیاز به تأیید")
    result.note = note
    if name != "payment_gateway":
        result.candidate = value
    result.rejected = getattr(results[name], "rejected", [])
    results[name] = result


def mentioned(part):
    return {tech for word, tech in TECH_NAMES.items()
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", part.lower())}


def mark_unclear(text, results):
    parts = [p for p in re.split(r"[!?؟;\n]|\.(?!\w)|,(?!\d)| ولی | اما ",
                                 normalize_text(text)) if p.strip()]
    past = [p for p in parts if PAST.search(p)]
    hedged = [p for p in parts if HEDGE.search(p)]
    firm = [p for p in parts if p not in past and p not in hedged]

    # «اپ موبایل» و «تحت وب» نوع پروژه‌اند، نه فناوری
    if results["technologies"].value:
        results["technologies"].value = [
            t for t in results["technologies"].value
            if not re.search(r"تحت وب|اپ |اپلیکیشن|موبایل|سایت", t)]

    # چند زمان متفاوت و هیچ‌کدام کنار «تحویل» نیست: حدس نزن، بپرس
    times = list(dict.fromkeys(
        f"{n} {unit}" for n, unit in re.findall(
            r"(\d+(?:\.\d+)?) ?(روز|هفته|ماه|سال)", words_to_digits(text))))
    if len(times) > 1 and not getattr(results["duration"], "from_delivery", False):
        results["duration"] = make_result(None, "ambiguous", "چند زمان در متن")
        results["duration"].note = ("چند زمان متفاوت در متن دیدم (" + "، ".join(times)
                                    + ").")

    # فناوری‌ای که فقط در گذشته یا با تردید آمده است
    technologies = results["technologies"].value or []
    firm_tech = set().union(*map(mentioned, firm))
    doubtful = [t for t in technologies if t not in firm_tech
                and any(t in mentioned(p) for p in past + hedged)]
    if doubtful:
        unsure(results, "technologies", technologies,
               "درباره " + "، ".join(doubtful) + " مطمئن نیستم (اشاره به گذشته یا با تردید). "
               "این بار هم استفاده شود؟")
        results["technologies"].doubtful = doubtful

    value = results["project_type"].value
    if results["project_type"].status == "extracted" and (past or hedged):
        clear = analyze_description(". ".join(firm))["project_type"]
        if clear.status != "extracted":
            unsure(results, "project_type", value,
                   f"نوع پروژه «{value}» را با اطمینان متوجه نشدم. همین را می‌خواهید؟")

    for part in hedged:
        if any(w in part for w in ("درگاه", "پرداخت آنلاین", "پرداخت اینترنتی")):
            unsure(results, "payment_gateway", None,
                   "درباره درگاه پرداخت با تردید نوشته‌اید.")
        for name, words in (("budget", ("بودجه",)), ("duration", ("مدت", "تحویل"))):
            value = results[name].value
            # فقط وقتی همان بخش خودش مقداری دارد؛ «تحویل ... یا ...» تردید نیست
            has_value = (MONEY_PATTERN.search(part) if name == "budget"
                         else parse_answer("duration", part) not in (None, "نامشخص"))
            if (value and results[name].status == "extracted" and has_value
                    and any(w in part for w in words)):
                shown = value_for_display(name, value)
                unsure(results, name, value,
                       f"{FIELD_LABELS[name]} را با تردید نوشته‌اید. همان {shown} درست است؟")
    return results


GREETING_WORDS = {
    "سلام", "درود", "علیک", "hi", "hello", "hey", "salam", "صبح", "عصر", "شب",
    "روز", "وقت", "بخیر", "به", "خیر", "خوبی", "خوبید", "چطوری", "چطورید",
    "حالت", "حالتون", "چطوره", "خسته", "نباشی", "نباشید", "خوب", "هستی", "هستید",
}
GREETING_STARTS = {"سلام", "درود", "hi", "hello", "hey", "salam", "صبح", "عصر",
                   "روز", "وقت", "شب", "خسته", "خوبی", "چطوری"}


def greeting_reply(text: str):
    """اگر پیام فقط احوال‌پرسی باشد پاسخ می‌دهد، وگرنه None."""
    words = re.findall(r"\w+", normalize_text(text).lower())
    if not words or words[0] not in GREETING_STARTS:
        return None
    if not all(word in GREETING_WORDS for word in words):
        return None
    if any(word in words for word in ("خوبی", "خوبید", "چطوری", "چطورید", "چطوره")):
        return "سلام! ممنون، آماده‌ام کمک کنم 😊"
    return "سلام! وقت بخیر 👋"


# ============================================================
# ورودی‌های غیرمنتظره
# ============================================================

NUMBER_WORDS = {"نیم": 0.5, "یه": 1, "یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5,
                "شش": 6, "شیش": 6, "هفت": 7, "هشت": 8, "نه": 9, "ده": 10,
                "یازده": 11, "دوازده": 12, "پانزده": 15, "هجده": 18,
                "بیست": 20, "سی": 30, "چهل": 40, "پنجاه": 50, "شصت": 60,
                "هفتاد": 70, "هشتاد": 80, "نود": 90, "صد": 100, "دویست": 200,
                "سیصد": 300, "چهارصد": 400, "پانصد": 500}
_WORD = r"(?:\d+(?:\.\d+)?|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + ")"
NUMBER_PHRASE = re.compile(
    rf"(?<!\w)({_WORD}(?: و {_WORD})*) (?=(?:میلیارد|میلیون|هزار|ماه|هفته|روز|سال))")

UNKNOWN_WORDS = ("نمی دانم", "نمیدانم", "نمی دونم", "نمیدونم", "فرقی ندارد",
                 "فرقی نداره", "مهم نیست", "معلوم نیست", "مشخص نیست", "نامشخص")


def words_to_digits(text: str) -> str:
    """«صد و بیست میلیون» → «120 میلیون»، «دو و نیم ماه» → «2.5 ماه»."""
    def total(match):
        parts = match.group(1).split(" و ")
        value = sum(NUMBER_WORDS[p] if p in NUMBER_WORDS else float(p) for p in parts)
        return f"{value:g} "
    converted = NUMBER_PHRASE.sub(total, normalize_text(text))
    return re.sub(r"(\d+) (ماه|سال|هفته) و نیمه?(?!\w)", r"\1.5 \2", converted)


def parse_answer(field_name: str, text: str):
    """پاسخ را بررسی و تبدیل می‌کند؛ None یعنی باید دوباره پرسیده شود."""
    answer = words_to_digits(text)
    if field_name != "payment_gateway" and any(w in answer for w in UNKNOWN_WORDS):
        return ["نامشخص"] if field_name == "technologies" else "نامشخص"

    if field_name != "payment_gateway":
        # «بله، ۵ ماه»، «آره همون ۳۰ میلیون»، «نه ۴۰ میلیون»
        lead, rest = split_leading_yes_no(answer)
        if lead is not None and rest:
            answer = rest
            if any(w in answer for w in UNKNOWN_WORDS):
                return ["نامشخص"] if field_name == "technologies" else "نامشخص"

    if field_name == "budget":
        value = _parse_basic(field_name, answer)
        # عدد بدون واحد و خیلی کوچک (مثل «۵۰») قابل قبول نیست
        return None if isinstance(value, int) and value < 10_000 else value

    if field_name == "duration":
        found = re.search(r"(\d+(?:\.\d+)?(?: (?:تا|الی) \d+)?) ?(روز|هفته|ماه|سال)", answer)
        return f"{found.group(1)} {found.group(2)}" if found else None

    if field_name == "budget_type":
        low = normalize_text(answer)
        if re.search(
                r"(?:قطعی|ثابت|دقیق)\s*(?:نیست|نه)|غیر\s*قطعی|غیرقطعی|"
                r"هنوز\s+قطعی\s+نشده|مشخص\s+نیست|معلوم\s+نیست", low):
            return "نامشخص"
        for words, kind in ((("سقف", "حداکثر"), "سقف بودجه"),
                            (("حدود", "تقریب", "تخمین"), "تقریبی"),
                            (("قطعی", "ثابت", "دقیق"), "قطعی")):
            if any(w in low for w in words):
                return kind
        if "نامشخص" in low:
            return "نامشخص"
        return None

    if field_name == "project_type":
        return parse_project_answer(answer)

    if field_name == "technologies":
        return parse_technology_answer(answer)

    if field_name == "payment_gateway":
        return _parse_basic(field_name, answer)

    if not re.search(r"\w", answer):
        return None
    return _parse_basic(field_name, answer)


TECH_EDIT_CUES = (
    "فناوری", "تکنولوژی", "استک", "اضافه", "حذف", "نمی خواه", "نمیخواه",
    "نمی خوام", "نمیخوام", "نمی خوایم", "نمیخوایم", "نخواه", "بدون",
    "نیاز ندار", "نباشه", "نباشند", "نباشد", "نگیر", "بردار", "به جای",
    "بهجای", "جاش", "عوض", "تبدیل", "بذار", "بزار", "بگذار", "هم باشه",
    "هم باشد", "هم داشته باش",
)


def find_tech_edit(text: str, pending=None):
    """تغییر فناوری‌ها را از متن آزاد استخراج می‌کند (افزودن/حذف/جایگزینی)."""
    clean = normalize_text(words_to_digits(text))
    low = clean.lower()
    has_cue = any(cue in low for cue in TECH_EDIT_CUES)
    techs = mentioned_technologies(clean)
    has_tech_word = any(cue in low for cue in ("فناوری", "تکنولوژی", "استک"))
    if not has_cue and not (has_tech_word and techs):
        return None

    remove_words = ("حذف", "بردار", "نگیر", "نمی خواه", "نمیخواه", "نمی خوام",
                    "نمیخوام", "نمی خوایم", "نمیخوایم", "نخواه", "بدون",
                    "نیاز ندار", "نباشه", "نباشند", "نباشد")
    add_words = ("اضافه", "بذار", "بزار", "بگذار", "هم باشه", "هم باشد",
                 "هم داشته باش")
    is_remove = any(word in low for word in remove_words)
    is_add = any(word in low for word in add_words)

    # «به جای PHP از Laravel استفاده کن» / «PHP نه، Laravel»
    if any(cue in low for cue in ("به جای", "بهجای", "جاش")):
        if len(techs) >= 2:
            return TechEdit(add=techs[1:], remove=techs[:1])
        if len(techs) == 1:
            tail = clean
            cue_pos = max(clean.find(c) for c in ("به جای", "بهجای", "جاش"))
            tail = clean[cue_pos:]
            old = techs[0]
            idx = tail.lower().find(normalize_text(old).lower())
            if idx >= 0:
                tail = tail[idx + len(old):]
            new = parse_technology_answer(tail) or []
            new = [item for item in new if item != old]
            if new:
                return TechEdit(add=new, remove=[old])
            return TechEdit(remove=[old])
        return None

    if " نه " in f" {low} " and len(techs) >= 2:
        left, right = re.split(r"\s+نه[،,]?\s+", clean, maxsplit=1)
        old = mentioned_technologies(left)
        new = mentioned_technologies(right) or parse_technology_answer(right) or []
        if old and new:
            return TechEdit(add=new, remove=old)

    if is_remove and not is_add:
        if techs:
            return TechEdit(remove=techs)
        if has_tech_word:
            free = _strip_tech_fillers(clean)
            if free:
                return TechEdit(remove=[free])
        return None

    if is_add:
        if techs:
            return TechEdit(add=techs)
        if has_tech_word:
            free = _strip_tech_fillers(clean)
            if free:
                return TechEdit(add=[free])
        return None

    if has_tech_word or has_cue:
        if techs:
            return TechEdit(replace=techs)
        free = _strip_tech_fillers(clean)
        if free and has_tech_word:
            return TechEdit(replace=[free])
    return None


def apply_tech_edit(current, edit: TechEdit, rejected=None):
    """اعمال TechEdit روی فهرست فعلی؛ (فهرست نو، حذف‌شده‌های واقعی) را برمی‌گرداند."""
    current = [t for t in (current or []) if t and t != "نامشخص"]
    removed = []
    if edit.replace is not None:
        new = list(dict.fromkeys(edit.replace))
        removed = [t for t in current if t not in new]
    else:
        new = list(current)
        for tech in edit.remove:
            match = next((t for t in new if t.lower() == tech.lower()), None)
            if match:
                new.remove(match)
                removed.append(match)
        for tech in edit.add:
            match = next((t for t in new if t.lower() == tech.lower()), None)
            if not match:
                new.append(tech)
    return new, removed


def _budget_from_text(norm: str):
    """مبلغ بودجه را از متن آزاد می‌گیرد؛ در صورت وجود «نه» آخرین مبلغ بعد از آن را ترجیح می‌دهد."""
    compact = re.sub(r"(?<=\d),(?=\d)", "", norm)
    matches = []
    for match in MONEY_PATTERN.finditer(compact):
        if not (match.group(2) or match.group(3)):
            # عدد خیلی بزرگ بدون واحد هم قابل قبول است
            try:
                if float(match.group(1)) < 100_000:
                    continue
            except ValueError:
                continue
        value = parse_answer("budget", match.group(0))
        if isinstance(value, int) and value >= 10_000:
            matches.append((match.start(), value))
    if not matches:
        return None
    no_positions = [m.start() for m in re.finditer(r"(?<!\w)نه(?!\w)", compact)]
    if no_positions:
        last_no = no_positions[-1]
        after = [item for item in matches if item[0] > last_no]
        if after:
            return after[-1][1]
    return matches[0][1]


def _gateway_correction(norm: str):
    segments = re.split(r"[,;،؛\n]|(?<=\s)و(?=\s)", norm)
    result = None
    for segment in segments:
        if not any(word in segment for word in ("درگاه", "پرداخت")):
            continue
        value = parse_answer("payment_gateway", segment)
        if value is None and re.search(r"(^|\s)(نه|خیر|نخیر)(\s|$)", segment):
            if not re.search(r"لازم|نیاز|باید|می خوا|داریم|دارد|هست", segment):
                value = False
        if value is not None:
            result = value
    return result


def _project_change(norm: str, pending=None):
    cats = project_type_from_text(norm)
    if len(cats) == 1:
        return cats[0]
    if len(cats) > 1:
        return None
    if "نوع پروژه" in norm or "نوعش" in norm:
        match = re.search(r"نوع(?:\s+پروژه|ش)?\s*(?:رو|را|هم)?\s*(.+)$", norm)
        if match:
            tail = match.group(1)
            if any(word in tail for word in (
                    "چی", "کدام", "درسته", "درست است", "عوض", "تغییر",
                    "ویرایش", "اصلاح", "بگو", "بپرس")):
                return None
            value = _strip_project_answer(tail)
            if value:
                return value
    return None


def find_corrections(text: str, pending=None) -> dict:
    """اصلاح‌های صریح یا پاسخ‌های دارای برچسب را از متن آزاد پیدا می‌کند."""
    from_text = words_to_digits(text)
    norm = normalize_text(from_text)
    low = norm.lower()
    found = {}

    money = _budget_from_text(norm)
    if money is not None:
        found["budget"] = money

    if any(word in norm for word in ("نوع بودجه", "نوعش")) or "بودجه" in norm:
        kind = parse_answer("budget_type", norm)
        if kind is not None:
            found["budget_type"] = kind
    elif pending == "budget_type":
        kind = parse_answer("budget_type", norm)
        if kind is not None:
            found["budget_type"] = kind

    duration = parse_answer("duration", norm)
    if duration is not None:
        support = any(word in norm for word in ("پشتیبانی", "گارانتی", "اقساط", "وام"))
        dur_cue = any(word in norm for word in (
            "مدت", "تحویل", "زمان اجرا", "طول پروژه", "زمان تحویل", "اجرا"))
        if not support or dur_cue or pending == "duration":
            found["duration"] = duration

    if any(word in norm for word in ("درگاه", "پرداخت")):
        gateway = _gateway_correction(norm)
        if gateway is not None:
            found["payment_gateway"] = gateway

    project = _project_change(norm, pending)
    if project is not None:
        found["project_type"] = project

    # ترتیب نمایش/اعلام تغییرها
    order = ("project_type", "budget", "budget_type", "duration",
             "payment_gateway")
    return {name: found[name] for name in order if name in found}


HELP_TEXT = ("پروژه را با زبان خودتان توضیح دهید. هر جا خواستید بنویسید:\n"
             "• خلاصه: وضعیت فعلی\n• شروع: گفتگوی جدید\n"
             "• نمی‌دانم: رد کردن سؤال\n"
             "• «بودجه را ۶۰ میلیون کن»: اصلاح مستقیم\n"
             "• وسط هر سؤال می‌توانید فیلد دیگری را اصلاح کنید؛ سؤال قبلی دوباره پرسیده می‌شود.\n"
             "• به سؤال‌های تأییدی با «بله/آره/درسته» یا «نه» جواب دهید یا مقدار درست را بنویسید.\n"
             "• برای فناوری‌ها: «Django و React»، «Redis را اضافه کن»، «PHP را حذف کن»، «به جای PHP لاراول بذار».")


class ProposalAnalyzerApp:
    def __init__(self, root: tk.Tk, analyzer=None):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("720x780")
        root.minsize(480, 540)
        root.configure(bg=BG)

        self.font = choose_persian_font(root)
        self.history = []  # (متن، فرستنده کاربر است؟، ساعت)
        self.state = "description"
        self.status = tk.StringVar(value="در حال بارگذاری مدل...")
        self.analyzer = analyzer or GlinerAnalyzer()
        self.jobs = queue.Queue()
        self.session = 0
        self.build_interface()
        self.model_ready = threading.Event()
        threading.Thread(target=self.load_model, daemon=True).start()
        self.root.after(100, self.poll)
        self.reset()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self.on_error

    # ---------- مدل (در نخ جدا تا پنجره قفل نشود) ----------

    def load_model(self):
        try:
            self.analyzer.load()
        except Exception as error:
            self.analyzer.error = str(error)
        self.model_ready.set()
        self.jobs.put(("loaded", None, None))

    def analyze_worker(self, session, text):
        self.model_ready.wait()
        try:
            text = words_to_digits(text) if "\n" not in text else "\n".join(
                words_to_digits(line) for line in text.split("\n"))
            rules = analyze_description(text)
        except Exception as exc:
            self.jobs.put(("analyzed", session, (empty_proposal(), str(exc))))
            return
        try:
            results, error = merge_results(text, rules, self.analyzer.extract(text)), None
        except Exception as exc:
            results, error = rules, str(exc)
        self.jobs.put(("analyzed", session,
                       (mark_unclear(text, refine_results(text, results)), error)))

    def poll(self):
        """فقط همین نخ اصلی به رابط دست می‌زند."""
        while not self.jobs.empty():
            kind, session, data = self.jobs.get()
            if kind == "loaded":
                if self.analyzer.error:
                    self.status.set("بدون مدل (فقط قاعده‌ها)")
                    self.add_message("مدل GLiNER2 بارگذاری نشد:\n" + self.analyzer.error)
                else:
                    self.status.set("آنلاین، GLiNER2 آماده است")
            elif session == self.session:  # نتیجه گفتگوی قبلی نادیده گرفته می‌شود
                results, error = data
                if error:
                    self.add_message("خطای مدل؛ فقط با قاعده‌ها تحلیل شد:\n" + error)
                self.results = results
                self.add_message("این‌ها را از متن شما برداشت کردم:\n\n" + self.summary())
                self.next_step()
                self.refresh_db()
        self.root.after(100, self.poll)

    # ---------- ساخت پنجره ----------

    def flat_button(self, parent, text, command, bg="white", fg=ACCENT):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground="#e8f1f8", activeforeground=ACCENT,
                         relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                         padx=12, pady=6, font=(self.font, 10))

    def build_interface(self):
        header = tk.Frame(self.root, bg=ACCENT, padx=12, pady=8)
        header.pack(side="top", fill="x")

        avatar = tk.Canvas(header, width=42, height=42, bg=ACCENT, highlightthickness=0)
        avatar.create_oval(1, 1, 41, 41, fill="#7fb4e0", outline="")
        avatar.create_text(21, 21, text="L", fill="white", font=(self.font, 15, "bold"))
        avatar.pack(side="right")

        titles = tk.Frame(header, bg=ACCENT)
        titles.pack(side="right", padx=10)
        tk.Label(titles, text=APP_TITLE, bg=ACCENT, fg="white",
                 font=(self.font, 12, "bold")).pack(anchor="e")
        tk.Label(titles, textvariable=self.status, bg=ACCENT, fg="#d3e6f5",
                 font=(self.font, 9)).pack(anchor="e")

        for text, command in (("فیلدهای دیتابیس", self.toggle_db),
                              ("گفتگوی جدید", self.reset)):
            button = self.flat_button(header, text, command, ACCENT, "white")
            button.pack(side="left", padx=2)

        bottom = tk.Frame(self.root, bg="white", padx=10, pady=8)
        bottom.pack(side="bottom", fill="x")

        send = tk.Canvas(bottom, width=44, height=44, bg="white",
                         highlightthickness=0, cursor="hand2")
        send.create_oval(2, 2, 42, 42, fill=ACCENT, outline="")
        send.create_polygon(32, 22, 13, 13, 18, 22, 13, 31, fill="white")
        # فلش رو به چپ، مطابق جهت راست‌به‌چپ
        send.scale("all", 22, 22, -1, 1)
        send.bind("<Button-1>", lambda e: self.send())
        send.pack(side="left", padx=(0, 8))

        self.entry = tk.Text(bottom, height=2, wrap="word", font=(self.font, 11),
                             relief="flat", bd=0, highlightthickness=0,
                             padx=8, pady=6, undo=True)
        self.entry.tag_configure("rtl", justify="right")
        self.entry.pack(side="right", fill="x", expand=True)
        self.entry.bind("<Return>", self.on_enter)
        # نشانگر واضح‌تر؛ و راست‌چین ماندن کادر حتی وقتی خالی است
        self.entry.configure(insertwidth=2, insertbackground=ACCENT,
                             insertofftime=400, cursor="xterm")
        self.entry.bind("<<Modified>>", self.keep_rtl)
        self.entry.bind("<Control-KeyPress>", self.on_shortcut)
        self.entry.bind("<Button-3>", self.entry_menu)
        self.keep_rtl()

        self.quick = tk.Frame(self.root, bg=BG)
        self.quick.pack(side="bottom", fill="x", padx=8, pady=4)

        self.area = tk.Frame(self.root, bg=BG)
        self.area.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(self.area, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(self.area, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="left", fill="y")
        self.canvas.pack(side="right", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<Button-3>", self.message_menu)

        self.build_db_panel()

        self.root.bind_all("<MouseWheel>", lambda e: self.scroll(-1 if e.delta > 0 else 1))
        self.root.bind_all("<Button-4>", lambda e: self.scroll(-1))
        self.root.bind_all("<Button-5>", lambda e: self.scroll(1))

    # ---------- کپی و چسباندن ----------

    def keep_rtl(self, event=None):
        self.entry.tag_add("rtl", "1.0", "end")
        self._ensure_entry_rtl()
        self.entry.edit_modified(False)

    def _ensure_entry_rtl(self):
        """ابتدای هر خطِ کادر ورودی علامت نامرئی RLM می‌گذارد تا فارسی همیشه
        راست‌به‌چپ و درست چیده شود (متن اصلی در send پاک‌سازی می‌شود)."""
        if getattr(self, "_rtl_busy", False):
            return
        self._rtl_busy = True
        try:
            last_line = int(self.entry.index("end-1c").split(".")[0])
            for line in range(1, last_line + 1):
                content = self.entry.get(f"{line}.0", f"{line}.end")
                if content and not content.startswith("\u200f"):
                    self.entry.insert(f"{line}.0", "\u200f")
                    self.entry.tag_add("rtl", f"{line}.0", f"{line}.end")
        finally:
            self._rtl_busy = False

    def on_shortcut(self, event):
        """Ctrl+C/V/X/A حتی وقتی زبان صفحه‌کلید فارسی است."""
        if os.name == "nt":  # کد کلید به زبان صفحه‌کلید وابسته نیست
            key = {65: "a", 67: "c", 86: "v", 88: "x"}.get(event.keycode)
        else:
            key = event.keysym.lower()
        if key == "a":
            self.entry.tag_add("sel", "1.0", "end-1c")
        elif key in ("c", "v", "x"):
            self.entry.event_generate(
                {"c": "<<Copy>>", "v": "<<Paste>>", "x": "<<Cut>>"}[key])
        else:
            return None
        return "break"  # تا عملیات دو بار انجام نشود

    def popup(self, event, items):
        menu = tk.Menu(self.root, tearoff=0, font=(self.font, 10))
        for label, command in items:
            menu.add_command(label=label, command=command)
        menu.tk_popup(event.x_root, event.y_root)

    def entry_menu(self, event):
        self.entry.focus_set()
        self.popup(event, [
            ("برش", lambda: self.entry.event_generate("<<Cut>>")),
            ("کپی", lambda: self.entry.event_generate("<<Copy>>")),
            ("چسباندن", lambda: self.entry.event_generate("<<Paste>>")),
            ("انتخاب همه", lambda: self.entry.tag_add("sel", "1.0", "end-1c")),
        ])

    def copy_text(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def message_menu(self, event):
        """راست‌کلیک روی هر پیام: کپی متن آن."""
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for item in self.canvas.find_overlapping(x, y, x, y):
            for tag in self.canvas.gettags(item):
                if tag.startswith("msg"):
                    text = self.history[int(tag[3:])][0]
                    self.popup(event, [("کپی پیام", lambda: self.copy_text(text))])
                    return

    # ---------- پنل فیلدهای دیتابیس ----------

    def build_db_panel(self):
        self.panel = tk.Frame(self.area, bg="white", padx=8, pady=8)
        tk.Label(self.panel, text="فیلدهای دیتابیس", bg="white", fg=ACCENT,
                 font=(self.font, 12, "bold")).pack(anchor="e", pady=(0, 8))
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", rowheight=32, font=(self.font, 10))
        self.db_tree = ttk.Treeview(self.panel, columns=("value", "type", "name"),
                                    show="headings")
        for column, title, width in (("value", "مقدار", 150),
                                     ("type", "نوع", 105),
                                     ("name", "نام فیلد", 125)):
            self.db_tree.heading(column, text=title)
            self.db_tree.column(column, width=width, anchor="e")
        self.db_tree.pack(fill="both", expand=True)

    def toggle_db(self):
        if self.panel.winfo_ismapped():
            self.panel.place_forget()
        else:
            self.refresh_db()
            self.panel.place(relx=1.0, y=0, anchor="ne", width=400, relheight=1.0)
            self.panel.lift()

    def refresh_db(self):
        self.db_tree.delete(*self.db_tree.get_children())
        for name, sql_type in DB_SCHEMA:
            if name == "description":
                value = self.description or "—"
            elif name == "confirmed":
                value = "بله" if self.state == "done" else "خیر"
            else:
                value = value_for_display(name, self.results[name].value)
            self.db_tree.insert("", "end", values=(value, sql_type, name))
        rejected = getattr(self.results["technologies"], "rejected", [])
        self.db_tree.insert("", "end", values=(
            "، ".join(rejected) or "—", "JSON", "rejected_technologies"))

    def scroll(self, direction):
        box = self.canvas.bbox("all")
        if box and box[3] > self.canvas.winfo_height():
            self.canvas.yview_scroll(direction * 2, "units")

    # ---------- پیام‌ها ----------

    def add_message(self, text: str, user: bool = False):
        self.history.append((text, user, time.strftime("%H:%M")))
        self.redraw()

    def rounded(self, x1, y1, x2, y2, r, **options):
        points = [x1+r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y2-r, x2, y2,
                  x2-r, y2, x1+r, y2, x1, y2, x1, y2-r, x1, y1+r, x1, y1]
        return self.canvas.create_polygon(points, smooth=True, **options)

    def redraw(self):
        """همه پیام‌ها را با حباب گرد از نو رسم می‌کند."""
        c = self.canvas
        c.delete("all")
        width = max(c.winfo_width(), 460)
        y = 12
        for index, (text, user, clock) in enumerate(self.history):
            # ابتدای هر خط علامت نامرئی RLM تا جهت پاراگراف راست‌به‌چپ شود
            # و کلمات فارسی در متن‌های ترکیبی با انگلیسی/عدد جابه‌جا نشوند.
            display = "\n".join(
                ("\u200f" + line) if line else line
                for line in text.split("\n"))
            item = c.create_text(0, y + 10, text=display, anchor="nw", justify="right",
                                 width=int(width * 0.68), font=(self.font, 11))
            x1, y1, x2, y2 = c.bbox(item)
            w = max(x2 - x1, 70) + 28
            left = width - w - 12 if user else 12
            c.move(item, left + w - 14 - x2, 0)
            bottom = y2 + 24
            fill = USER_BG if user else BOT_BG
            shape = self.rounded(left, y, left + w, bottom, 16, fill=fill, outline="")
            c.tag_lower(shape, item)
            c.addtag_withtag(f"msg{index}", shape)
            c.addtag_withtag(f"msg{index}", item)
            c.create_text(left + 12, bottom - 6, anchor="sw", text=clock,
                          fill="#8a9aa5", font=(self.font, 8))
            y = bottom + 8
        c.configure(scrollregion=(0, 0, width, max(y, c.winfo_height())))
        c.yview_moveto(1.0)

    def set_quick(self, *options):
        for child in self.quick.winfo_children():
            child.destroy()
        for option in options:
            if isinstance(option, tuple):
                label, value = option
            else:
                label = value = option
            self.flat_button(self.quick, label,
                             lambda v=value: self.handle(v)).pack(side="right", padx=3)

    def on_enter(self, event):
        if event.state & 0x0001:  # Shift+Enter یعنی خط جدید
            return None
        self.send()
        return "break"

    def send(self):
        text = self.entry.get("1.0", "end").replace("\u200f", "").strip()
        if text:
            self.entry.delete("1.0", "end")
            self.handle(text)

    # ---------- منطق گفتگو ----------

    def reset(self):
        self.session += 1
        self.saved = False
        self.history = []
        self.results = empty_proposal()
        self.description = ""
        self.pending = None
        self.state = "description"
        self.set_quick()
        self.add_message("سلام! پروژه‌تان را با زبان خودتان توضیح دهید.\n"
                         "(Enter برای ارسال، Shift+Enter برای خط جدید)")
        self.refresh_db()
        self.entry.focus_set()

    def handle(self, text: str):
        self.add_message(text, user=True)
        self.process(text)
        self.refresh_db()

    def process(self, text: str):
        command = normalize_text(text).strip(" .!؟?")

        if command in ("شروع", "شروع مجدد", "/reset"):
            self.reset()
            return
        if command in ("راهنما", "کمک", "/help"):
            self.add_message(HELP_TEXT)
            return
        if command in ("ممنون", "مرسی", "متشکرم", "تشکر", "خداحافظ", "خسته نباشید"):
            self.add_message("خواهش می‌کنم 🌹")
            return
        if self.state == "busy":
            self.add_message("چند لحظه صبر کنید، هنوز در حال تحلیلم.")
            return
        if command in ("خلاصه", "/status"):
            self.add_message(self.summary())
            return

        if self.state == "asking":
            self.handle_asking(text, command)
            return

        names = {normalize_text(label): name for name, label in FIELD_LABELS.items()}
        if self.state == "editing":
            if command in names:
                self.ask(names[command], intro=f"✏️ ویرایش {FIELD_LABELS[names[command]]}:")
                return
            changes = find_corrections(text)
            edit = find_tech_edit(text)
            if changes or edit:
                self.apply_corrections(changes, edit)
                self.next_step(intro="ادامه:")
                return
            self.add_message("یکی از دکمه‌های زیر را انتخاب کنید یا مقدار جدید را بنویسید.")
            return

        if self.state in ("review", "done"):
            changes = find_corrections(text)
            edit = find_tech_edit(text)
            if changes or edit:
                self.apply_corrections(changes, edit)
                if self.state == "done":
                    self.state = "review"
                self.next_step(intro="ادامه:")
                return
            accept = parse_yes_no(text) is True or command in (
                "تایید", "تأیید", "تایید می کنم", "تأیید می کنم", "تایید میکنم",
                "تأیید میکنم")
            if self.state == "review" and accept:
                text = "تأیید"

        if self.state == "description" and len(command.split()) < 3:
            probe = analyze_description(words_to_digits(text))
            if all(r.status == "missing" for r in probe.values()):
                self.add_message("کمی بیشتر توضیح دهید؛ چه چیزی می‌خواهید ساخته شود؟")
                return

        self.run_flow(text)

    # ---------- پرسش و پاسخ هوشمند ----------

    def handle_asking(self, text: str, command: str):
        pending = self.pending
        if pending is None:
            self.state = "review"
            self.next_step()
            return
        result = self.results[pending]

        reply = greeting_reply(text)
        if reply:
            self.add_message(reply)
            self.ask(pending, intro="سؤال فعلی همچنان باز است:")
            return
        if command in ("", "یعنی چی", "یعنی چه", "متوجه نشدم", "چی", "چیه", "بگو"):
            self.ask(pending, intro="سؤال فعلی همچنان باز است:")
            return

        plain_yes = parse_yes_no(text)
        lead, rest = split_leading_yes_no(text)
        has_candidate = hasattr(result, "candidate")
        skip = any(word in words_to_digits(text) for word in UNKNOWN_WORDS)

        if has_candidate and pending == "technologies":
            if self.handle_tech_confirmation(text, plain_yes, lead, rest):
                return
        elif has_candidate:
            if plain_yes is True:
                self._store_field(pending, result.candidate, source="تأیید کاربر",
                                  status="confirmed")
                self.next_step()
                return
            if plain_yes is False:
                restored = self._result_without_candidate(pending)
                self.results[pending] = restored
                self.ask(pending, intro="باشه؛ مقدار درست را بنویسید:")
                return
            if skip:
                self._store_field(pending, "نامشخص", source="پاسخ کاربر")
                self.next_step()
                return
            if lead is True and rest:
                new_value = parse_answer(pending, rest)
                if new_value is not None and self._same_value(
                        pending, new_value, result.candidate):
                    self._store_field(pending, result.candidate, source="تأیید کاربر",
                                      status="confirmed")
                    self.next_step()
                    return

        changes = find_corrections(text, pending=pending)
        edit = find_tech_edit(text) if pending != "technologies" else None
        applied = set()
        if changes or edit:
            applied = self.apply_corrections(changes, edit)
            if pending in applied:
                self.next_step()
                return

        # اگر کاربر وسط سؤال، فیلد دیگری را اصلاح کرده، متن او را به‌زور
        # پاسخ «نوع پروژه» (عنوان آزاد) تفسیر نکنیم.
        direct = None if (applied and pending == "project_type") else \
            self._direct_pending_value(pending, text)
        if direct is not None:
            self._store_field(pending, direct, source="پاسخ مستقیم کاربر")
            self.next_step()
            return

        if applied:
            self.ask(pending, intro="⏳ سؤال بی‌جواب همچنان باز است:")
            return

        if has_candidate:
            self.add_message("لطفاً بگویید «بله» یا «نه»؛ یا مقدار درست را بنویسید.\n"
                             + self._question_parts(pending)[0])
            self._set_question_quick(pending)
        else:
            self.add_message("متوجه نشدم. " + self._question_parts(pending)[0])
            self._set_question_quick(pending)

    def _direct_pending_value(self, pending, text):
        options = self._pending_options(pending)
        if options:
            picked = self._pick_option(text, options)
            if picked is not None:
                if words_to_digits(text).strip() in UNKNOWN_WORDS:
                    return "نامشخص"
                value = parse_answer(pending, picked)
                return value if value is not None else picked
        return parse_answer(pending, text)

    def _pending_options(self, name):
        result = self.results[name]
        if hasattr(result, "candidate"):
            return None
        value = result.value
        if result.status == "ambiguous" and isinstance(value, str) and " / " in value:
            return [part.strip() for part in value.split(" / ") if part.strip()]
        return None

    def _pick_option(self, text, options):
        norm = normalize_text(words_to_digits(text)).lower()
        ordinal_words = (
            (("اولین", "اولی", "اول", "گزینه اول", "گزینه 1", "1"), 0),
            (("دومین", "دومی", "دوم", "گزینه دوم", "گزینه 2", "2"), 1),
            (("سومین", "سومی", "سوم", "گزینه سوم", "گزینه 3", "3"), 2),
            (("چهارمین", "چهارمی", "چهارم", "گزینه چهارم", "4"), 3),
            (("آخری", "آخر"), -1),
        )
        for words, index in ordinal_words:
            for word in words:
                if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", norm):
                    pos = index if index >= 0 else len(options) + index
                    if 0 <= pos < len(options):
                        return options[pos]
        matched = []
        for option in options:
            for form in {normalize_text(option).lower(),
                         normalize_text(value_for_display("budget", option)).lower()
                         if option.replace(".", "").isdigit() else None}:
                if not form:
                    continue
                idx = norm.find(form)
                if idx >= 0:
                    matched.append((idx, option))
        if matched:
            matched.sort()
            if len(matched) > 1 and "یا" in norm and not re.search(
                    r"(^|\s)(نه|خیر)(\s|$)", norm):
                return None
            return matched[-1][1]
        return None

    def handle_tech_confirmation(self, text, plain_yes, lead, rest):
        pending = "technologies"
        result = self.results[pending]
        candidate = list(result.candidate)
        doubtful = list(getattr(result, "doubtful", []))
        rejected = list(getattr(result, "rejected", []))
        skip = any(word in words_to_digits(text) for word in UNKNOWN_WORDS)

        if plain_yes is True:
            self._store_field(pending, candidate, source="تأیید کاربر",
                              status="confirmed", rejected=rejected)
            self.next_step()
            return True
        if plain_yes is False:
            firm = [t for t in candidate if t not in doubtful] or ["نامشخص"]
            self._store_field(pending, firm, source="پاسخ کاربر",
                              rejected=rejected + [t for t in doubtful if t not in rejected])
            if doubtful:
                self.add_message("✖ حذف شد: " + "، ".join(doubtful)
                                 + " (فناوری مشکوک)")
            self.next_step()
            return True
        if skip:
            firm = [t for t in candidate if t not in doubtful] or ["نامشخص"]
            self._store_field(pending, firm, source="پاسخ کاربر", rejected=rejected)
            self.next_step()
            return True

        if lead is False and rest:
            rest_techs = parse_technology_answer(rest)
            if rest_techs:
                if all(t in doubtful for t in rest_techs):
                    new = [t for t in candidate if t not in rest_techs]
                    new_rejected = rejected + [t for t in rest_techs if t not in rejected]
                    self._store_field(pending, new or ["نامشخص"],
                                      source="اصلاح کاربر", rejected=new_rejected)
                    self.add_message("✖ حذف شد: " + "، ".join(rest_techs))
                    self.next_step()
                    return True
                removed = [t for t in candidate if t not in rest_techs]
                new_rejected = list(rejected) + [
                    t for t in removed if t not in rejected]
                self._store_field(pending, rest_techs, source="اصلاح کاربر",
                                  rejected=new_rejected)
                if removed:
                    self.add_message("✖ حذف شد: " + "، ".join(removed)
                                     + " (از فناوری‌ها)")
                self.next_step()
                return True

        edit = find_tech_edit(text)
        if edit and not edit.is_empty():
            new, removed = apply_tech_edit(candidate, edit, rejected)
            if new != candidate or removed:
                new_rejected = list(rejected) + [
                    t for t in edit.remove if t not in rejected]
                self._store_field(pending, new or ["نامشخص"],
                                  source="اصلاح کاربر", rejected=new_rejected)
                if removed:
                    self.add_message("✖ حذف شد: " + "، ".join(removed)
                                     + " (از فناوری‌ها)")
                self.next_step()
                return True

        raw = parse_technology_answer(text)
        if raw and not any(word in normalize_text(text) for word in (
                "نمی خواه", "نمیخواه", "حذف", "بدون", "نه ")):
            removed = [t for t in candidate if t not in raw]
            new_rejected = list(rejected) + [
                t for t in removed if t not in rejected]
            self._store_field(pending, raw, source="اصلاح کاربر",
                              rejected=new_rejected)
            if removed:
                self.add_message("✖ حذف شد: " + "، ".join(removed)
                                 + " (از فناوری‌ها)")
            self.next_step()
            return True
        return False

    def _set_question_quick(self, name):
        _prompt, choices = self._question_parts(name)
        self.set_quick(*choices)

    def _field_has_value(self, name, value):
        if value is None:
            return False
        if name == "technologies":
            return bool(value)
        if isinstance(value, str):
            return bool(value.strip()) and value.strip() != "نامشخص"
        return True

    def _same_value(self, name, old, new):
        if name == "technologies":
            return sorted(map(str, old or [])) == sorted(map(str, new or []))
        return old == new

    def _result_without_candidate(self, name):
        old = self.results[name]
        blank = make_result(None, "missing", "", "مقدار درست را بنویسید.")
        if hasattr(old, "rejected"):
            blank.rejected = list(old.rejected)
        return blank

    def _store_field(self, name, value, source="", status="user", rejected=None):
        """مقدار را ثبت/اصلاح می‌کند و پیام شفاف تغییر را برمی‌گرداند."""
        old = self.results.get(name) or FieldResult()
        old_value, old_status = old.value, old.status
        old_display = value_for_display(name, old_value)
        new_display = value_for_display(name, value)
        old_present = self._field_has_value(name, old_value)
        new_present = self._field_has_value(name, value)
        old_rejected = list(getattr(old, "rejected", []) or [])
        if rejected is None:
            rejected = old_rejected

        result = make_result(value, status, source)
        if name == "technologies":
            new_lower = {str(t).lower() for t in (value or []) if t != "نامشخص"}
            cleaned_rejected = []
            for tech in rejected:
                if (tech and tech != "نامشخص"
                        and str(tech).lower() not in new_lower
                        and tech not in cleaned_rejected):
                    cleaned_rejected.append(tech)
            result.rejected = cleaned_rejected
        elif hasattr(old, "rejected"):
            result.rejected = old_rejected
        self.results[name] = result

        if (old_status == "ambiguous" and isinstance(old_value, str)
                and " / " in old_value and new_present
                and new_display in [value_for_display(name, part.strip())
                                    for part in old_value.split(" / ")]):
            message = f"✅ انتخاب شد: {FIELD_LABELS[name]} = {new_display}"
        elif not old_present:
            message = f"✅ ثبت شد: {FIELD_LABELS[name]} = {new_display}"
        elif self._same_value(name, old_value, value):
            if source == "تأیید کاربر" or old_status in ("extracted", "ambiguous"):
                message = f"✅ تأیید شد: {FIELD_LABELS[name]} = {new_display}"
            else:
                message = f"✅ ثبت شد: {FIELD_LABELS[name]} = {new_display}"
        else:
            message = (f"✏️ اصلاح شد: {FIELD_LABELS[name]}: "
                       f"{old_display} → {new_display}")
        self.add_message(message)
        self.saved = False
        return message

    def _display_option(self, name, option):
        if name == "budget":
            try:
                return format_money(int(float(str(option).replace(",", ""))))
            except ValueError:
                return option
        return option

    def _question_parts(self, name):
        """متن سؤال و دکمه‌های سریع متناسب با وضعیت فیلد."""
        result = self.results[name]
        if hasattr(result, "candidate"):
            if name == "technologies":
                candidate = list(result.candidate or [])
                doubtful = list(getattr(result, "doubtful", []) or [])
                firm = [t for t in candidate if t not in doubtful]
                firm_text = "، ".join(firm) or "—"
                doubtful_text = "، ".join(doubtful) or "—"
                prompt = (f"فناوری‌های قطعی: {firm_text}\n"
                          f"درباره {doubtful_text} مطمئن نیستم. "
                          f"{doubtful_text} استفاده شود؟\n"
                          f"(بله = تأیید همه؛ نه = حذف {doubtful_text})")
                choices = [("بله، درسته", "بله، درسته"),
                           ("نه، حذفش کن", "نه"),
                           ("نمی‌دانم", "نمی‌دانم")]
                return prompt, choices
            display = value_for_display(name, result.candidate)
            if name == "budget":
                prompt = f"بودجه {display} تومان درست است؟"
            elif name == "project_type":
                prompt = f"نوع پروژه «{display}» درست است؟"
            elif name == "duration":
                prompt = f"مدت اجرای پروژه «{display}» درست است؟"
            else:
                prompt = f"{FIELD_LABELS[name]} «{display}» درست است؟"
            if result.note and "تردید" not in result.note:
                prompt += "\n" + result.note
            choices = [("بله، درسته", "بله، درسته"),
                       ("نه، اصلاحش می‌کنم", "نه")]
            if name != "payment_gateway":
                choices.append(("نمی‌دانم", "نمی‌دانم"))
            return prompt, choices

        options = self._pending_options(name)
        if options:
            shown = [self._display_option(name, option) for option in options]
            joined = " یا ".join(shown)
            if name == "budget":
                question = f"کدام مبلغ بودجه درست است؟ {joined} تومان؟"
            elif name == "duration":
                question = f"کدام مدت اجرا درست است؟ {joined}؟"
            elif name == "project_type":
                question = f"کدام نوع پروژه؟ {joined}؟"
            elif name == "budget_type":
                question = f"نوع بودجه کدام است؟ {joined}؟"
            else:
                question = f"{FIELD_LABELS[name]} کدام است؟ {joined}؟"
            prompt = ((result.note + "\n") if result.note else "") + question
            choices = [(label, option) for label, option in zip(shown, options)]
            choices.append(("نامشخص", "نامشخص"))
            return prompt, choices

        prompt = ((result.note + "\n") if result.note else "") + QUESTIONS[name]
        if name == "payment_gateway":
            choices = [("بله", "بله"), ("خیر", "خیر")]
        elif name == "budget_type":
            choices = [("قطعی", "قطعی"), ("تقریبی", "تقریبی"),
                       ("سقف", "سقف"), ("نامشخص", "نامشخص")]
        else:
            choices = [("نامشخص", "نامشخص")]
        return prompt, choices

    def apply_corrections(self, changes, tech_edit=None, source="اصلاح کاربر"):
        changed = set()
        for name in ("project_type", "budget", "budget_type", "duration",
                     "payment_gateway"):
            if changes and name in changes and changes[name] is not None:
                self._store_field(name, changes[name], source=source)
                changed.add(name)
        if tech_edit is not None and not tech_edit.is_empty():
            old = self.results["technologies"]
            old_value = list(old.value or [])
            old_rejected = list(getattr(old, "rejected", []) or [])
            new, removed = apply_tech_edit(old_value, tech_edit, old_rejected)
            new_rejected = list(old_rejected)
            for tech in removed + list(tech_edit.remove):
                if (tech not in new_rejected
                        and all(str(tech).lower() != str(t).lower() for t in new)):
                    new_rejected.append(tech)
            if new or removed or new != old_value:
                self._store_field("technologies", new, source=source,
                                  rejected=new_rejected)
                changed.add("technologies")
                if removed:
                    self.add_message("✖ حذف شد: " + "، ".join(removed)
                                     + " (از فناوری‌ها)")
        self.saved = False
        return changed

    def on_close(self):
        if self.description and not self.saved and not messagebox.askyesno(
                APP_TITLE, "اطلاعات ذخیره نشده است. خارج می‌شوید؟", parent=self.root):
            return
        self.root.destroy()

    def on_error(self, kind, error, trace):
        """خطای پیش‌بینی نشده: برنامه بسته نمی‌شود و جزئیات ثبت می‌شود."""
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_llm_error.log")
        try:
            with open(path, "a", encoding="utf-8") as log:
                log.write("".join(traceback.format_exception(kind, error, trace)))
        except OSError:
            pass
        self.add_message(f"خطای پیش‌بینی نشده:\n{error}")

    def run_flow(self, text: str):
        command = normalize_text(text)

        reply = greeting_reply(text)
        if reply:
            if self.state == "description":
                reply += "\nپروژه‌تان را توضیح دهید."
            elif self.state == "asking":
                reply += "\n" + QUESTIONS[self.pending]
            self.add_message(reply)
            return

        if self.state == "description":
            self.description = text
            self.state = "busy"
            self.add_message("در حال تحلیل متن...")
            threading.Thread(target=self.analyze_worker,
                             args=(self.session, text), daemon=True).start()

        elif self.state == "busy":
            self.add_message("چند لحظه صبر کنید، هنوز در حال تحلیلم.")

        elif self.state == "asking":
            value = parse_answer(self.pending, text)
            if value is None:
                self.add_message("متوجه نشدم. " + self._question_parts(self.pending)[0])
                return
            self._store_field(self.pending, value, source="پاسخ مستقیم کاربر")
            self.next_step()

        elif self.state == "editing":
            names = {normalize_text(label): name for name, label in FIELD_LABELS.items()}
            if command not in names:
                self.add_message("یکی از دکمه‌های زیر را انتخاب کنید.")
                return
            self.ask(names[command])

        elif self.state == "review":
            if command == "تایید" or command == "تأیید":
                for result in self.results.values():
                    result.status = "confirmed"
                self.state = "done"
                self.set_quick("ذخیره JSON", "ویرایش")
                self.add_message("اطلاعات تأیید شد ✅ حالا می‌توانید ذخیره کنید.")
            elif command == "ویرایش":
                self.start_editing()
            else:
                self.add_message("«تأیید» یا «ویرایش» را انتخاب کنید.")

        elif self.state == "done":
            if command == "ذخیره JSON":
                self.save_json()
            elif command == "ویرایش":
                self.start_editing()
            else:
                self.add_message("برای تحلیل متن تازه، «گفتگوی جدید» را بزنید.")

    def summary(self):
        lines = []
        for name, result in self.results.items():
            mark = {"missing": "❌", "ambiguous": "⚠"}.get(result.status, "✔")
            lines.append(f"{mark} {FIELD_LABELS[name]}: "
                         f"{value_for_display(name, result.value)}")
            if name == "technologies" and getattr(result, "rejected", None):
                lines.append("✖ فناوری‌های ردشده: " + "، ".join(result.rejected))
        return "\n".join(lines)

    def set_field(self, name, value, source):
        self.results[name] = make_result(value, "user", source)

    def ask(self, name, intro=""):
        self.pending = name
        self.state = "asking"
        prompt, choices = self._question_parts(name)
        self.add_message((intro + "\n" if intro else "") + prompt)
        self.set_quick(*choices)

    def next_step(self, intro=""):
        for name, result in self.results.items():
            if result.status in ("missing", "ambiguous"):
                self.ask(name, intro=intro)
                return
        self.state = "review"
        self.set_quick("تأیید", "ویرایش")
        self.add_message("خلاصه نهایی:\n\n" + self.summary() + "\n\nتأیید می‌کنید؟")

    def start_editing(self):
        self.state = "editing"
        self.set_quick(*FIELD_LABELS.values())
        self.add_message("کدام مورد را اصلاح کنم؟ (روی دکمه بزنید یا مقدار جدید را بنویسید)")

    def save_json(self):
        path = filedialog.asksaveasfilename(
            parent=self.root, title="ذخیره اطلاعات پروپوزال",
            defaultextension=".json", filetypes=[("JSON files", "*.json")],
            initialfile="proposal_data.json",
        )
        if not path:
            return
        data = {"description": self.description, "confirmed": True,
                "fields": result_to_json_dict(self.results),
                "rejected_technologies": getattr(
                    self.results["technologies"], "rejected", [])}
        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, indent=4)
            self.saved = True
            self.add_message(f"ذخیره شد:\n{path}")
        except OSError as error:
            messagebox.showerror("خطا در ذخیره", str(error))


# ============================================================
# ۱۱) اجرای برنامه
# ============================================================

def run_tests():
    cases = [("budget", "صد و بیست میلیون تومان", 120_000_000),
             ("budget", "یک و نیم میلیارد", 1_500_000_000),
             ("budget", "۵۰", None), ("budget", "نمی‌دانم", "نامشخص"),
             ("duration", "سه ماهه", "3 ماه"), ("duration", "زود", None),
             ("budget_type", "حدوداً", "تقریبی"), ("payment_gateway", "نه", False)]
    failed = [(f, t, parse_answer(f, t)) for f, t, want in cases if parse_answer(f, t) != want]
    assert find_corrections("بودجه را ۶۰ میلیون تومان کن") == {"budget": 60_000_000}
    assert find_corrections("درگاه پرداخت نمی‌خواهیم") == {"payment_gateway": False}
    print(f"{len(cases) - len(failed)}/{len(cases)} OK", failed or "")



def run_interactive_tests():
    """Regression tests for extraction, routing, ambiguity, and conversation state."""
    checks = []

    def check(name, condition):
        checks.append((name, bool(condition)))

    class MockAnalyzer:
        model = object()
        def __init__(self, fail=False):
            self.calls = 0
            self.fail = fail
        def extract_raw(self, text):
            self.calls += 1
            if self.fail:
                raise RuntimeError("mock GLiNER2 failure")
            return {"json": {"proposal": {}}, "classify": {}}

    def make_app(pending="technologies", analyzer=None):
        from types import MethodType
        app = ProposalAnalyzerAppV2.__new__(ProposalAnalyzerAppV2)
        app.results = v1.empty_proposal()
        app.pending = pending
        app.state = "asking"
        app.analyzer = analyzer if analyzer is not None else MockAnalyzer()
        app.messages = []
        app.saved = True
        app.add_message = MethodType(lambda self, msg: self.messages.append(str(msg)), app)
        app.set_quick = MethodType(lambda self, *args: None, app)
        app._question_parts = MethodType(lambda self, name: ("سؤال " + name, []), app)
        app._set_question_quick = MethodType(lambda self, name: None, app)
        app.ask = MethodType(
            lambda self, name, intro="": (setattr(self, "pending", name),
                setattr(self, "state", "asking"),
                self.messages.append((intro + " سؤال " + name).strip())), app)
        app.next_step = MethodType(
            lambda self: (setattr(self, "state", "next"), self.messages.append("NEXT")), app)
        return app

    # 1. Alternative durations stay ambiguous and retain both candidates.
    app = make_app("duration")
    app.handle_asking("سه یا چهار ماه", "")
    r = app.results["duration"]
    check("01 duration alternatives remain ambiguous",
          r.status == "ambiguous" and "3 ماه" in str(r.value) and "4 ماه" in str(r.value)
          and app.pending == "duration")

    # 2. A duration correction must not be stored as technology.
    app = make_app("technologies")
    app.results["technologies"] = v1.make_result(["React", "Django"], "user")
    app.results["duration"] = v1.make_result("2 ماه", "user")
    app.handle_asking("نه، مدت اجرای پروژه ۳ ماه است", "")
    check("02 route duration while technology is active",
          app.results["duration"].value == "3 ماه"
          and app.results["technologies"].value == ["React", "Django"]
          and app.pending == "technologies")

    # 3. Duration correction while budget is active leaves budget and question intact.
    app = make_app("budget")
    app.results["budget"] = v1.make_result(700_000_000, "user")
    app.handle_asking("مدت پروژه ۴ ماهه", "")
    check("03 route duration while budget is active",
          app.results["duration"].value == "4 ماه"
          and app.results["budget"].value == 700_000_000 and app.pending == "budget")

    # 4. Multiple fields are independently extracted.
    parsed = analyze_interactive_response(
        "بودجه ۵۰۰ میلیون تومان و مدت پروژه ۳ ماه است", MockAnalyzer())
    check("04 multi-field budget and duration",
          parsed["budget"].value == 500_000_000
          and parsed["duration"].value == "3 ماه")

    # 5. A non-technology answer must never become a technology value.
    app = make_app("technologies")
    app.handle_asking("مدت اجرای پروژه ۳ ماه است", "")
    check("05 reject duration as technology",
          app.results["technologies"].status == "missing"
          and app.results["duration"].value == "3 ماه")

    # 6. Mixed technology edit correctly removes and adds the named technologies.
    app = make_app("technologies")
    app.results["technologies"] = v1.make_result(["React", "Django"], "user")
    app.handle_asking("React را حذف کن و Vue را اضافه کن", "")
    check("06 technology remove/add", app.results["technologies"].value == ["Django", "Vue"])

    # 7. Negated gateway request is false.
    parsed = analyze_interactive_response("درگاه پرداخت نمی‌خواهیم", MockAnalyzer())
    check("07 gateway negation", parsed["payment_gateway"].value is False
          and parsed["payment_gateway"].status != "ambiguous")

    # 8. Hedged gateway request is not treated as true.
    parsed = analyze_interactive_response("شاید درگاه لازم داشته باشیم", MockAnalyzer())
    check("08 ambiguous gateway", parsed["payment_gateway"].status == "ambiguous"
          and parsed["payment_gateway"].value is None)

    # 9. Two budget alternatives remain ambiguous.
    parsed = analyze_interactive_response("بودجه ۴۰۰ یا ۵۰۰ میلیون تومان است", MockAnalyzer())
    check("09 budget alternatives", parsed["budget"].status == "ambiguous"
          and "400000000" in str(parsed["budget"].value)
          and "500000000" in str(parsed["budget"].value))

    # 10. Budget type is independently recognized without repeating an amount.
    parsed = analyze_interactive_response("نوع بودجه تقریبی است، نه قطعی", MockAnalyzer())
    check("10 budget type correction", parsed["budget_type"].value == "تقریبی")

    # 11. Unrelated text does not change the active duration field.
    app = make_app("duration")
    app.results["duration"] = v1.make_result("2 ماه", "user")
    app.handle_asking("هفته بعد جلسه داریم", "")
    check("11 unrelated answer rejected", app.results["duration"].value == "2 ماه"
          and app.pending == "duration" and app.state == "asking")

    # 12. A direct, definite duration answer is accepted.
    app = make_app("duration")
    app.handle_asking("۳ ماه", "")
    check("12 direct active-field answer", app.results["duration"].value == "3 ماه"
          and app.results["duration"].status == "user")

    # 13. Implicit confirmation resolves a previous ambiguous value, not active tech.
    app = make_app("technologies")
    app.results["duration"] = v1.make_result("3 ماه / 4 ماه", "ambiguous")
    app.handle_asking("نه، همون سه ماه درسته", "")
    check("13 implicit confirmation of prior field",
          app.results["duration"].value == "3 ماه"
          and app.results["duration"].status == "confirmed"
          and app.results["technologies"].status == "missing"
          and app.pending == "technologies")

    # 14. Two labelled fields are routed independently and the active question remains.
    app = make_app("technologies")
    app.handle_asking("مدت ۳ ماه و بودجه ۵۰۰ میلیون تومان باشد", "")
    check("14 multi-field correction preserves active question",
          app.results["duration"].value == "3 ماه"
          and app.results["budget"].value == 500_000_000
          and app.pending == "technologies")

    # 15. An ambiguous later suggestion cannot overwrite a firm user value.
    app = make_app("technologies")
    app.results["duration"] = v1.make_result("3 ماه", "confirmed")
    app.handle_asking("شاید مدت پروژه ۴ ماه باشد", "")
    check("15 protect confirmed value from ambiguous overwrite",
          app.results["duration"].value == "3 ماه"
          and app.results["duration"].status == "confirmed")

    # 16. Persian, Arabic, English digits, and number words normalize equally.
    vals = [analyze_interactive_response(x, MockAnalyzer())["duration"].value
            for x in ("۳ ماه", "٣ ماه", "3 ماه", "سه ماه")]
    check("16 digit and number-word normalization", len(set(vals)) == 1 and vals[0] == "3 ماه")

    # 17. GLiNER2 is called for an interactive free-form answer.
    mock = MockAnalyzer()
    analyze_interactive_response("مدت پروژه ۳ ماه است", mock)
    app_unknown = make_app("duration", mock)
    app_unknown.handle_asking("نمی‌دانم", "")
    check("17 GLiNER2 called for free-form and unknown replies",
          mock.calls == 2 and app_unknown.results["duration"].value == "نامشخص")

    # 18. Model failure falls back safely and preserves unrelated existing data.
    failing = MockAnalyzer(fail=True)
    app = make_app("technologies", failing)
    app.results["budget"] = v1.make_result(900_000_000, "confirmed")
    app.handle_asking("مدت پروژه ۳ ماه است", "")
    check("18 GLiNER2 failure fallback",
          failing.calls == 1 and app.results["budget"].value == 900_000_000
          and app.results["duration"].value == "3 ماه"
          and app.results["technologies"].status == "missing")

    # 19. Multiple corrections from another field leave the same active question open.
    app = make_app("technologies")
    app.handle_asking("مدت پروژه ۴ ماه است", "")
    first_ok = app.pending == "technologies" and app.results["duration"].value == "4 ماه"
    app.handle_asking("بودجه ۶۰۰ میلیون تومان است", "")
    check("19 retain active question across successive corrections",
          first_ok and app.pending == "technologies"
          and app.results["budget"].value == 600_000_000)

    # 20. Every one of the six fields can be corrected while a different question is active.
    cases = [
        ("project_type", "نوع پروژه فروشگاه اینترنتی است", "project_type"),
        ("budget", "بودجه ۵۰۰ میلیون تومان است", "budget"),
        ("budget_type", "نوع بودجه تقریبی است", "budget_type"),
        ("duration", "مدت پروژه ۳ ماه است", "duration"),
        ("technologies", "فناوری‌ها React و Django است", "technologies"),
        ("payment_gateway", "درگاه پرداخت نمی‌خواهیم", "payment_gateway"),
    ]
    routed = True
    for field, phrase, active in cases:
        app = make_app("budget" if field == "technologies" else "technologies")
        original_pending = app.pending
        app.handle_asking(phrase, "")
        value = app.results[field].value
        good = value not in (None, [], "") and app.pending == original_pending
        if field == "technologies":
            good = good and "React" in value and "Django" in value
        if field == "payment_gateway":
            good = good and value is False
        routed = routed and good and app.state == "asking"
    check("20 route all six fields independently", routed)

    passed = sum(ok for _, ok in checks)
    print(f"Interactive tests: {passed}/{len(checks)} passed")
    for name, ok in checks:
        print(("PASS" if ok else "FAIL") + " - " + name)
    return passed, len(checks)


def ensure_gliner_interpreter():
    """
    اگر gliner2 در پایتون فعلی نصب نباشد، برنامه را با پایتون محیط مجازی
    که gliner2 در آن نصب است دوباره اجرا می‌کند.
    """
    import importlib.util
    if (importlib.util.find_spec("gliner2")
            or not os.path.isfile(VENV_PYTHON)
            or os.environ.get("GLINER_REEXEC")):
        return
    env = dict(os.environ, GLINER_REEXEC="1")
    result = subprocess.run(
        [VENV_PYTHON, os.path.abspath(__file__), *sys.argv[1:]], env=env)
    sys.exit(result.returncode)


def main():
    """نقطه شروع اجرای برنامه."""
    if "--test" in sys.argv:
        run_tests()
        return
    ensure_gliner_interpreter()
    load_custom_font()
    root = tk.Tk()
    ProposalAnalyzerApp(root)
    root.mainloop()


# ============================================================
# بخش ۲: نسخه ۲ (GLiNER2 + گاردهای قوی)
# ============================================================

# کد نسخه ۲ در اصل روی ماژول نسخه ۱ با نام v1 کار می‌کرد؛ اکنون همه‌چیز
# در همین فایل است و v1 به خود همین ماژول اشاره می‌کند.
v1 = sys.modules[__name__]

MODEL_ID = v1.MODEL_ID
VENV_PYTHON = v1.VENV_PYTHON

# ============================================================
# ۱) اسکیمای GLiNER2 و آستانه‌ها
# ============================================================

JSON_SCHEMA = {
    "proposal": [
        "project_type::str::نوع پروژه مثل فروشگاه اینترنتی، سایت شرکتی، سیستم مدیریتی، اپلیکیشن موبایل، وب‌سایت خبری، وب‌سایت آموزشی",
        "budget::str::مبلغ بودجه پروژه همراه واحد پول مثل ۵۰ میلیون تومان یا ۱ میلیارد ریال",
        "duration::str::مدت اجرای پروژه مثل ۳ ماه، ۲ تا ۴ ماه، سه ماه و نیم",
        "technologies::list::فناوری‌ها، زبان‌ها و فریم‌ورک‌های برنامه‌نویسی مثل پایتون، جنگو، لاراول، React، FastAPI، Next.js، Node.js، Flutter، Docker",
    ]
}

CLASSIFY_TASKS = {
    "project_type": {
        "labels": {
            "فروشگاه اینترنتی": "سایت فروشگاهی یا فروش آنلاین",
            "سایت شرکتی": "سایت معرفی شرکت",
            "سیستم مدیریتی": "نرم‌افزار سازمانی و مدیریتی",
            "اپلیکیشن موبایل": "برنامه موبایل",
            "وب‌سایت خبری": "سایت خبری",
            "وب‌سایت آموزشی": "سایت یا پلتفرم آموزشی",
        },
        "multi_label": True,
    },
    "budget_type": {"labels": {
        "قطعی": "مبلغ دقیق و ثابت",
        "تقریبی": "مبلغ حدودی و تقریبی",
        "سقف": "حداکثر مبلغ یا تا سقف",
    }},
    "payment_gateway": {"labels": {
        "بله": "درگاه پرداخت یا پرداخت آنلاین لازم است",
        "خیر": "درگاه پرداخت یا پرداخت آنلاین لازم نیست",
    }},
}

RAW_THRESHOLD = 0.15          # آستانه استخراج خام مدل (پایین تا گاردها تصمیم بگیرند)
MIN_TECH_CONF = 0.25          # حداقل اطمینان برای فناوری خام مدل
MIN_MODEL_MONEY_CONF = 0.25   # حداقل اطمینان برای مبلغ خام مدل
MIN_MODEL_DURATION_CONF = 0.25
MIN_MODEL_PROJECT_CONF = 0.45
MIN_CLASSIFY_CONF = 0.55
MIN_BUDGET_TYPE_CONF = 0.70

# ============================================================
# ۲) الگوهای گاردها (زمینه، گذشته، تردید، نفی)
# ============================================================

_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670]")


def strip_diacritics(part):
    """حذف اعراب (مثل «احتمالاً» → «احتمالا») برای تطبیق مطمئن الگوها."""
    return _DIACRITICS.sub("", part or "")


PAST_V2 = re.compile(
    r"قبلی|قبلا|قبلنا|قبلش|قبل تر|پارسال|سال گذشته|ماه گذشته|هفته گذشته|"
    r"دفعه (قبل|پیش)|پیش از این|سابقا|سابق|مدتی پیش|مدتی قبل|"
    r"(?:سال|ماه|هفته|روز|چند وقت|چند سال) (?:پیش|قبل)|گذشته|"
    r"سال (?:13|14)\d\d|سال \d{2}(?!\d)"
)
HEDGE = v1.HEDGE
# نشانگرهای تردید برای تعیین دامنه‌ی تردید روی فناوری‌ها (بدون «یا»)
HEDGE_MARKERS = re.compile(r"شاید|احتمالا|مطمئن نیست|تصمیم نگرفت|ممکن(?:ه| است)|ممکنه")
REJECT_V2 = re.compile(
    r"نمی ?خواه|نمی ?خوام|نمی ?خوایم|نمیخواه|نمیخوام|نمیخوایم|"
    r"نباشد|نباشه|نیست|نیستیم|نیستی|بدون |"
    r"قرار نیست|استفاده نکن|نکنیم|نکنه|نیاز نداریم|نیازی نداریم|"
    r"(?:^|\s)نه (?:با|از)(?=\s)|"
    r"تمایلی.*ندار|نیازی.*ندار|قصد.*ندار|احتیاجی.*ندار|لازم.*ندار"
)
_CLAUSE_DELIM = re.compile(r"[!?؟;\n]|\.(?![A-Za-z0-9])|(?<=\s)(?:ولی|اما|الان|حالا)(?=\s)")


def split_clauses(text):
    """متن را به جمله/بندهای موقعیت‌دار تقسیم می‌کند."""
    clauses = []
    pos = 0
    for match in _CLAUSE_DELIM.finditer(text):
        end = match.start()
        if text[pos:end].strip():
            clauses.append({"start": pos, "end": end, "text": text[pos:end].strip()})
        pos = match.end()
    if pos < len(text) and text[pos:].strip():
        clauses.append({"start": pos, "end": len(text), "text": text[pos:].strip()})
    return clauses


def is_past(part):
    return bool(PAST_V2.search(strip_diacritics(part)))


def is_hedge(part):
    return bool(HEDGE.search(strip_diacritics(part)))


def is_rejection(part):
    return bool(REJECT_V2.search(strip_diacritics(part)))


def clause_for_item(clauses, text, item):
    """بندی که اسپن مدل در آن قرار دارد را برمی‌گرداند."""
    start = item.get("start")
    end = item.get("end")
    if isinstance(start, int) and isinstance(end, int):
        for clause in clauses:
            if start < clause["end"] and end > clause["start"]:
                return clause
    span = (item.get("text") or "").strip()
    idx = text.find(span) if span else -1
    if idx >= 0:
        for clause in clauses:
            if clause["start"] <= idx < clause["end"]:
                return clause
    return None


# ============================================================
# ۳) گارد نوع پروژه (نگاشت به دسته استاندارد + شاهد متنی)
# ============================================================

PROJECT_EXTRA = [
    ("اپلیکیشن موبایل", [
        "اپلیکیشن اندروید", "اپلیکیشن ios", "اپ اندروید", "اپ ios",
        "اپلیکیشن موبایلی", "اپلیکیشن های موبایل", "اپلیکیشن موبایل",
        "برنامه اندروید", "برنامه ios", "اپلیکیشن آیفون",
    ]),
]


def canonical_projects(value):
    """همه دسته‌های استانداردی که با این متن/برچسب هم‌خوانی دارند."""
    norm = v1.normalize_text(value)
    found = []
    for name, keywords in list(v1.PROJECT_PATTERNS) + PROJECT_EXTRA:
        if any(v1.normalize_text(k) in norm for k in keywords):
            found.append(name)
    for name in [n for n, _ in v1.PROJECT_PATTERNS] + [n for n, _ in PROJECT_EXTRA]:
        if v1.normalize_text(name) == norm and name not in found:
            found.append(name)
    return list(dict.fromkeys(found))


GENERIC_PROJECT_WORDS = {
    "نرم افزاری", "نرم افزار", "برنامه نویسی", "برنامه", "فنی", "سایت", "وب سایت",
    "اپلیکیشن", "اپ", "سیستم", "سامانه", "پلتفرم", "فروشگاه", "خدمات", "محصول",
}


def _is_generic_project_span(span):
    """عبارت‌های کلی مثل «نرم‌افزاری» نوع پروژه محسوب نمی‌شوند."""
    norm = v1.normalize_text(span).strip().lower()
    norm = re.sub(r"^پروژه(?: های)?\s+", "", norm)
    return norm in GENERIC_PROJECT_WORDS


def _first_item(value):
    if isinstance(value, list):
        value = [x for x in value if isinstance(x, dict)]
        return max(value, key=lambda x: x.get("confidence", 0)) if value else None
    return value if isinstance(value, dict) else None


def _classify_items(value):
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [x for x in value if isinstance(x, dict)]
    return []


def _field_items(rows, field):
    items = []
    for row in rows:
        value = row.get(field)
        if isinstance(value, list):
            items.extend(x for x in value if isinstance(x, dict))
        elif isinstance(value, dict):
            items.append(value)
    return items


def _project_items(rows):
    return _field_items(rows, "project_type")


def guard_project_type(text, clauses, rows, classify):
    firm = [c for c in clauses if not is_past(c["text"]) and not is_hedge(c["text"])]
    current = [c for c in clauses if not is_past(c["text"])]
    firm_text = " . ".join(c["text"] for c in firm)
    current_text = " . ".join(c["text"] for c in current)
    firm_cats = canonical_projects(firm_text)
    current_cats = canonical_projects(current_text)

    if len(firm_cats) > 1:
        return v1.make_result(" / ".join(firm_cats), "ambiguous", "چند نوع پروژه در متن",
                              "چند نوع پروژه در متن فعلی پیدا شد؛ باید مشخص شود کدام درست است.")

    out_candidate = None
    out_conf = 0
    for item in sorted(_project_items(rows), key=lambda x: x.get("confidence", 0), reverse=True):
        conf = item.get("confidence", 0)
        span = (item.get("text") or "").strip()
        clause = clause_for_item(clauses, text, item)
        if not span or clause is None or is_past(clause["text"]):
            continue
        cats = canonical_projects(span)
        if conf >= MIN_MODEL_PROJECT_CONF and len(cats) == 1 and cats[0] in current_cats:
            if cats[0] in firm_cats:
                return v1.make_result(cats[0], "extracted", f"GLiNER2: {span}")
            result = v1.make_result(
                cats[0], "ambiguous", "نیاز به تأیید",
                f"نوع پروژه «{cats[0]}» با تردید ذکر شده است. همین را می‌خواهید؟")
            result.candidate = cats[0]
            return result
        if (not cats and conf >= 0.15 and not is_hedge(clause["text"])
                and not _is_generic_project_span(span) and conf > out_conf):
            out_candidate, out_conf = span, conf

    for entry in sorted(_classify_items(classify.get("project_type")),
                        key=lambda x: x.get("confidence", 0), reverse=True):
        label = entry.get("label", "")
        conf = entry.get("confidence", 0)
        cats = canonical_projects(label)
        if conf >= MIN_CLASSIFY_CONF and len(cats) == 1 and cats[0] in current_cats:
            if cats[0] not in firm_cats:
                continue
            return v1.make_result(cats[0], "extracted", f"GLiNER2 classification: {label}")
        if len(cats) > 1 and conf >= MIN_CLASSIFY_CONF:
            return v1.make_result(" / ".join(cats), "ambiguous", "چند نوع پروژه",
                                  "مدل چند نوع پروژه را محتمل دانست؛ باید مشخص شود.")

    if len(firm_cats) == 1:
        return v1.make_result(firm_cats[0], "extracted", "شاهد متنی + گارد نوع پروژه")
    if len(current_cats) == 1:
        result = v1.make_result(current_cats[0], "ambiguous", "نیاز به تأیید",
                                f"نوع پروژه «{current_cats[0]}» با تردید ذکر شده است. همین را می‌خواهید؟")
        result.candidate = current_cats[0]
        return result
    if out_candidate:
        result = v1.make_result(out_candidate, "ambiguous", "نیاز به تأیید",
                                f"نوع پروژه «{out_candidate}» در دسته‌های استاندارد نیست. همین را می‌خواهید؟")
        result.candidate = out_candidate
        return result
    return v1.make_result(status="missing", note="نوع پروژه از متن قابل تشخیص نبود.")


# ============================================================
# ۴) گارد بودجه و نوع بودجه
# ============================================================

BUDGET_KEYWORDS_V2 = list(dict.fromkeys(list(v1.BUDGET_KEYWORDS) + ["خرج", "اعتبار", "بوجه"]))
NEGATIVE_BUDGET = [
    "بودجه نداریم", "بودجه ندارم", "بودجه مشخص نیست", "بودجه تعیین نشده",
    "فعلا بودجه نداریم", "فعلاً بودجه نداریم", "هزینه مشخص نیست",
    "بودجه تصویب نشده", "بودجه‌ای نداریم", "بودجه ای نداریم",
    "بودجه نامشخص", "بودجه اش مشخص نیست", "اعتبار نداریم", "بودجه در نظر گرفته نشده",
]
NEGATIVE_BUDGET_RE = re.compile(
    r"(?:بودجه|اعتبار)(?: مون| مان| ش| م| تون| شون| ای| اش| های)?"
    r"(?:\s+(?:پروژه|این پروژه|کل|اولیه|دقیق))?\s*"
    r"(?:هنوز|فعلا|کاملا|اصلا|فعلی)?\s*"
    r"(?:مشخص نیست|تعیین نشده|تصویب نشده|نامشخص|مشخص نشده|در نظر گرفته نشده|قطعی نشده|نیست)"
    r"|(?:بودجه|اعتبار)(?: مون| مان| ش| م| تون| شون| ای| اش| های)?\s+"
    r"(?:نداریم|ندارم|ندارد|نمی دونیم|نمی دانیم)"
)
# بخش‌هایی که مبلغشان بودجه پروژه نیست (هزینه‌های جانبی، مبلغی که صریحاً از بودجه جدا شده)
BUDGET_DISTRACTOR = re.compile(
    r"ربطی به بودجه|جدا از بودجه|غیر از بودجه|علاوه بر بودجه|به غیر از بودجه|بی ربط به بودجه|جزو بودجه نیست"
)
WEAK_BUDGET_CONTEXT = re.compile(r"تمدید|دامنه|هاست|میزبانی|اشتراک|سرور|تبلیغات|سالانه|ماهانه|هر سال|هر ماه|پشتیبانی|مالیات|جریمه")
CUE_CAP_STRICT = re.compile(r"تا\s*سقف|حداکثر|نهایتا|نهایتاً|نهایت")
CUE_APPROX = re.compile(r"حدود|تقریب|نزدیک")
CUE_EXACT = re.compile(r"قطعی|دقیق|ثابت|مسلم")
# «قطعی نیست»، «هنوز قطعی نشده» و مانند آن نباید نشانه‌ی قطعی بودن بودجه حساب شود.
_CUE_NEG_RE = re.compile(
    r"(?:قطعی|دقیق|ثابت|مسلم|حدود|تقریبی|تقریب|نزدیک|سقف|حداکثر|نهایتا|نهایت)\s+"
    r"(?:نیست|نشده|نباشد|نامشخص|نمی\s*شود|نیستند)"
)
_PART_DURATION_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:روز|هفته|ماه|سال)")
_PART_GATEWAY_RE = re.compile(r"پرداخت|درگاه")
BUDGET_UNCERTAIN = re.compile(
    r"قطعی\s+نیست|قطعی\s+نشده|هنوز\s+قطعی|تصویب\s+نشده|هنوز\s+تصویب|"
    r"در\s+حد\s+پیشنهاد|مطمئن\s+نیست|شاید"
)


def _parse_money(span):
    value = v1.parse_answer("budget", span)
    return value if isinstance(value, int) else None


def _has_currency(span):
    return bool(re.search(r"تومان|تومن|ریال", span))


def _budget_chunks(text):
    return [c.strip() for c in re.split(r"[؛;!؟\n]|\.(?![A-Za-z0-9])", text) if c.strip()]


def _segment_is_distractor(seg):
    if BUDGET_DISTRACTOR.search(seg):
        return True
    if ("بودجه" not in seg
            and any(k in seg for k in ("هزینه", "مبلغ", "سرمایه", "خرج", "اعتبار", "بوجه"))
            and WEAK_BUDGET_CONTEXT.search(seg)):
        return True
    return False


def scan_budget_mentions(text):
    """مبلغ‌های بودجه را بند به بند پیدا می‌کند؛ بندهای گذشته و هزینه‌های جانبی حذف می‌شوند."""
    mentions = []
    for chunk in _budget_chunks(text):
        if is_past(chunk):
            continue
        if not any(k in chunk for k in BUDGET_KEYWORDS_V2):
            continue
        for segment in re.split(r",", chunk):
            if _segment_is_distractor(segment):
                continue
            for mm in v1.MONEY_PATTERN.finditer(segment):
                if not (mm.group(2) or mm.group(3)):
                    continue
                amount = _parse_money(mm.group(0))
                if amount is None:
                    continue
                mentions.append({
                    "amount": amount,
                    "currency": bool(mm.group(3)),
                    "source": segment.strip()[:100],
                })
    return mentions


def _split_linked_parts(clause_text):
    """تقسیم بند به بخش‌ها؛ هر بخش بعد از اولی با ویرگول یا «و» به قبلی وصل است."""
    pieces = []
    for chunk in re.split(r",", clause_text):
        for piece in re.split(r"(?<=\s)و(?=\s)", chunk):
            piece = piece.strip()
            if piece:
                pieces.append(piece)
    return [(index > 0, piece) for index, piece in enumerate(pieces)]


def _cue_kind(scope, part):
    """نوع بودجه از روی یک بخش؛ نشانه‌های منفی‌شده (قطعی نیست) حذف می‌شوند."""
    cleaned = _CUE_NEG_RE.sub(" ", part)
    if CUE_CAP_STRICT.search(cleaned) or (scope == "budget" and "سقف" in cleaned):
        return "سقف بودجه"
    if CUE_APPROX.search(cleaned):
        return "تقریبی"
    if CUE_EXACT.search(cleaned):
        return "قطعی"
    return None


def _is_cue_continuation(part):
    if len(part) > 45 or _PART_DURATION_RE.search(part) or _PART_GATEWAY_RE.search(part):
        return False
    return _cue_kind("cont", part) is not None


def budget_context_parts(text):
    """بخش‌های مرتبط با بودجه: بخش‌های دارای کلیدواژه بودجه + ادامه‌های وصل‌شده با «و/،»."""
    parts = []
    for clause in split_clauses(text):
        if is_past(clause["text"]):
            continue
        prev_budget = False
        for linked, part in _split_linked_parts(clause["text"]):
            if any(k in part for k in BUDGET_KEYWORDS_V2):
                prev_budget = not _segment_is_distractor(part)
                if prev_budget:
                    parts.append(("budget", part))
            elif linked and prev_budget and _is_cue_continuation(part):
                # مثل «... و قطعی است» یا «...، تا سقف»
                parts.append(("cont", part))
            else:
                prev_budget = False
    return parts


def guard_budget(text, rows, classify):
    clauses = split_clauses(text)
    current_text = " . ".join(c["text"] for c in clauses if not is_past(c["text"]))
    if (any(phrase in current_text for phrase in NEGATIVE_BUDGET)
            or NEGATIVE_BUDGET_RE.search(current_text)):
        return (v1.make_result("تعیین نشده", "user", "عبارت منفی مربوط به بودجه"),
                v1.make_result("نامشخص", "user", "عبارت منفی مربوط به بودجه"))

    mentions = scan_budget_mentions(text)
    for item in _field_items(rows, "budget"):
        if item.get("confidence", 0) < MIN_MODEL_MONEY_CONF:
            continue
        clause = clause_for_item(clauses, text, item)
        if clause is not None:
            if is_past(clause["text"]) or is_rejection(clause["text"]):
                continue
            seg = _segment_info_for_item(clause, item)[2]
            if _segment_is_distractor(seg) or BUDGET_DISTRACTOR.search(clause["text"]):
                continue
        span = (item.get("text") or "").strip()
        amount = _parse_money(span)
        if amount is not None:
            mentions.append({"amount": amount, "currency": _has_currency(span),
                             "source": span[:100]})

    merged = {}
    for mention in mentions:
        amount = mention["amount"]
        if amount not in merged:
            merged[amount] = dict(mention)
        else:
            merged[amount]["currency"] = merged[amount]["currency"] or mention["currency"]
    amounts = list(merged.values())

    if not amounts:
        return (v1.make_result(status="missing", note="مبلغی در نزدیکی واژه‌های بودجه پیدا نشد."),
                v1.make_result(status="missing", note="نوع بودجه مشخص نیست."))

    if len(amounts) > 1:
        values = " / ".join(v1.format_money(a["amount"]) for a in amounts)
        source = " | ".join(a["source"] for a in amounts)
        return (v1.make_result(values, "ambiguous", source,
                               "چند مبلغ مرتبط با بودجه پیدا شد؛ کاربر باید مبلغ درست را انتخاب کند."),
                v1.make_result(None, "ambiguous", source,
                               "به دلیل وجود چند مبلغ، نوع بودجه هم نیاز به بررسی دارد."))

    item_amount = amounts[0]
    budget_result = v1.make_result(item_amount["amount"], "extracted", item_amount["source"])
    if not item_amount["currency"]:
        budget_result.status = "ambiguous"
        budget_result.note = "واحد پول در متن مشخص نیست؛ فرض برنامه تومان است و باید بررسی شود."
        budget_result.candidate = item_amount["amount"]
    elif (is_hedge(item_amount["source"])
          or BUDGET_UNCERTAIN.search(strip_diacritics(item_amount["source"]))):
        budget_result.status = "ambiguous"
        budget_result.note = "مبلغ بودجه با تردید یا بدون قطعیت ذکر شده؛ باید تأیید شود."
        budget_result.candidate = item_amount["amount"]

    # نوع بودجه فقط از بخش‌های مرتبط با بودجه (دارای کلیدواژه بودجه یا ادامه وصل‌شده)؛
    # طبقه‌بند مدل وقتی هیچ شاهدی در متن نیست قابل اعتماد نیست.
    parts = budget_context_parts(text)
    kinds = []
    for scope, part in parts:
        label = _cue_kind(scope, part)
        if label and label not in kinds:
            kinds.append(label)
    kind = next((label for label in ("سقف بودجه", "تقریبی", "قطعی") if label in kinds), None)

    type_result = None
    if kind:
        source = " / ".join(part for _, part in parts)[:120] if parts else item_amount["source"]
        type_result = v1.make_result(kind, "extracted", "گارد نوع بودجه: " + source)
    if type_result is None:
        type_result = v1.make_result(status="missing", source=item_amount["source"],
                                     note="مبلغ پیدا شد، اما قطعی یا تقریبی یا سقف بودن آن مشخص نیست.")
    return budget_result, type_result


# ============================================================
# ۵) گارد مدت اجرا
# ============================================================

DURATION_RE = re.compile(
    r"(\d+(?:\.\d+)?(?:\s*(?:تا|الی)\s*\d+(?:\.\d+)?)?)\s*(روز|هفته|ماه|سال)ه?")


DURATION_SUPPORT = re.compile(r"پشتیبانی|گارانتی|ضمانت|آموزش|قرارداد|مالکیت|اجاره|اشتراک|اعتبار|بیمه")
DURATION_CONTEXT = re.compile(r"مدت|زمان|اجرا|تحویل|طول|راه اندازی|زمان بندی|زمانبندی|تکمیل|پایان")


def _clean_duration(value):
    return re.sub(r"(ماه|هفته|روز|سال)ه$", r"\1", value.strip())


def _duration_parts(clause_text):
    return [p.strip() for p in re.split(r",|(?<=\s)و(?=\s)", clause_text) if p.strip()]


def _is_support_part(part):
    return bool(DURATION_SUPPORT.search(part) and not DURATION_CONTEXT.search(part))


def guard_duration(text, clauses, rows):
    values = {}
    hedged = {}
    for item in _field_items(rows, "duration"):
        if item.get("confidence", 0) < MIN_MODEL_DURATION_CONF:
            continue
        span = (item.get("text") or "").strip()
        clause = clause_for_item(clauses, text, item)
        if clause is None or is_past(clause["text"]):
            continue
        if any(span and span in part and _is_support_part(part)
               for part in _duration_parts(clause["text"])):
            continue
        parsed = v1.parse_answer("duration", span)
        if parsed and parsed != "نامشخص":
            key = _clean_duration(parsed)
            values.setdefault(key, "GLiNER2: " + span)
            seg = _segment_info_for_item(clause, item)[2]
            hedged[key] = hedged.get(key, False) or is_hedge(seg) or is_hedge(clause["text"])

    for clause in clauses:
        if is_past(clause["text"]):
            continue
        for part in _duration_parts(clause["text"]):
            if _is_support_part(part):
                continue
            for match in DURATION_RE.finditer(part):
                number = re.sub(r"\s+", " ", match.group(1).strip())
                value = f"{number} {match.group(2)}"
                key = _clean_duration(value)
                values.setdefault(key, part[:100])
                hedged[key] = hedged.get(key, False) or is_hedge(part)

    if not values:
        return v1.make_result(status="missing", note="مدت اجرای پروژه در متن مشخص نشده است.")
    if len(values) > 1:
        return v1.make_result(" / ".join(values.keys()), "ambiguous",
                              " | ".join(values.values()),
                              "چند مدت متفاوت در متن پیدا شد؛ باید مشخص شود کدام درست است.")
    value, source = next(iter(values.items()))
    if hedged.get(value):
        result = v1.make_result(value, "ambiguous", source,
                                "مدت اجرا با تردید ذکر شده؛ باید تأیید شود.")
        result.candidate = value
        return result
    return v1.make_result(value, "extracted", source)


# ============================================================
# ۶) گارد فناوری‌ها (فیلتر گذشته/ردشده/تردید + نگاشت استاندارد)
# ============================================================

TECH_ALIASES = {}


def _build_tech_aliases():
    for alias, name in v1.TECH_NAMES.items():
        TECH_ALIASES[v1.normalize_text(alias).lower()] = name
    for tech, aliases in v1.TECHNOLOGIES.items():
        TECH_ALIASES.setdefault(tech.lower(), tech)
        for alias in aliases:
            TECH_ALIASES[v1.normalize_text(alias).lower()] = tech
    TECH_ALIASES.update({
        "nextjs": "Next.js", "next.js": "Next.js", "next js": "Next.js",
        "nodejs": "Node.js", "node.js": "Node.js", "node js": "Node.js",
        "tailwind": "Tailwind CSS", "tailwindcss": "Tailwind CSS", "tailwind css": "Tailwind CSS",
        "flutter": "Flutter", "firebase": "Firebase", "docker": "Docker",
        "asp.net core": "ASP.NET Core", "asp.net": "ASP.NET Core", "asp net core": "ASP.NET Core",
        "sql server": "SQL Server", "mssql": "SQL Server",
        "fastapi": "FastAPI", "fast api": "FastAPI", "فست ای پی آی": "FastAPI",
        "flask": "Flask", "فلسک": "Flask",
        "mysql": "MySQL", "مای اس کیو ال": "MySQL",
        "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "پستگرس": "PostgreSQL",
        "woocommerce": "WooCommerce", "وردپرس": "WordPress", "wordpress": "WordPress",
        "typescript": "TypeScript", "javascript": "JavaScript", "java script": "JavaScript",
        "جاوا اسکریپت": "JavaScript", "kotlin": "Kotlin", "کاتلین": "Kotlin",
        "mongo": "MongoDB", "mongodb": "MongoDB", "مانگو دی بی": "MongoDB",
        "redis": "Redis", "ردیس": "Redis",
        "express": "Express", "express.js": "Express", "expressjs": "Express",
        "java": "Java", "جاوا": "Java",
        "spring boot": "Spring Boot", "springboot": "Spring Boot", "اسپرینگ بوت": "Spring Boot",
        "kubernetes": "Kubernetes", "k8s": "Kubernetes",
        "graphql": "GraphQL", "swift": "Swift", "سویفت": "Swift",
        "svelte": "Svelte", "sveltekit": "SvelteKit",
        "react native": "React Native", "react-native": "React Native", "reactnative": "React Native",
        "ری اکت نیتیو": "React Native", "ری‌اکت نیتیو": "React Native",
        "react": "React", "react.js": "React", "reactjs": "React",
        "vue": "Vue", "vue.js": "Vue", "vuejs": "Vue",
        "python": "Python", "پایتون": "Python",
        "django": "Django", "جنگو": "Django",
        "laravel": "Laravel", "لاراول": "Laravel",
        "php": "PHP", "پی اچ پی": "PHP",
        "odoo": "Odoo", "اودو": "Odoo",
    })


_build_tech_aliases()

# پاسخ‌های آزاد کاربر در UI هم از همان نام‌های استاندارد نسخه ۲ استفاده کنند.
for _alias, _name in TECH_ALIASES.items():
    v1.TECH_NAMES.setdefault(_alias, _name)

# کلمات چندمعنی: وقتی واژه در معنای غیرفناوری به کار رفته، فناوری حساب نشود
# (مثل «قهوه جاوا» یا «مار پایتون»)
TECH_FALSE_CONTEXT = {
    "جاوا": re.compile(r"قهوه|عربیکا|رست|جزیره|فنجان"),
    "java": re.compile(r"coffee|island"),
    "پایتون": re.compile(r"مار|افعی|خزنده|بوآ|پیتون"),
    "python": re.compile(r"snake|مار|افعی|خزنده"),
}


def _false_tech_context(alias, window):
    pattern = TECH_FALSE_CONTEXT.get(alias)
    return bool(pattern and pattern.search(window))


def aliases_with_positions(part):
    """فناوری‌های موجود در متن با موقعیت؛ عبارت‌های بلندتر اولویت دارند (React Native نه React)."""
    low = v1.normalize_text(part).lower()
    found = []
    taken = []
    for alias in sorted(TECH_ALIASES, key=len, reverse=True):
        if not alias:
            continue
        if re.search(r"[a-z]", alias):
            pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        else:
            pattern = re.escape(alias)
        for match in re.finditer(pattern, low):
            if any(match.start() < end and match.end() > start for start, end in taken):
                continue
            window = low[max(0, match.start() - 12):match.end() + 8]
            if _false_tech_context(alias, window):
                continue
            taken.append((match.start(), match.end()))
            found.append((match.start(), match.end(), TECH_ALIASES[alias]))
    return found


def aliases_in_text(part):
    return {name for _, _, name in aliases_with_positions(part)}


def _hedge_marker_starts(seg):
    """موقعیت نشانگرهای تردید در یک بخش؛ تردید فقط روی موارد بعد از نشانگر اثر دارد."""
    cleaned = strip_diacritics(seg)
    return [m.start() for m in HEDGE_MARKERS.finditer(cleaned)]


def _comma_segments(part):
    """بند را به بخش‌های جداشده با ویرگول تقسیم می‌کند (برای تعیین دامنه تردید)."""
    segments, start = [], 0
    for match in re.finditer(r",", part):
        segments.append((start, match.start(), part[start:match.start()]))
        start = match.end()
    segments.append((start, len(part), part[start:]))
    return segments


def _segment_info_for_item(clause, item):
    """بخش ویرگولیِ بند که اسپن مدل در آن قرار دارد: (شروع، پایان، متن)."""
    ctext = clause["text"]
    start, end = item.get("start"), item.get("end")
    rel_start = rel_end = None
    if isinstance(start, int) and isinstance(end, int):
        rel_start, rel_end = start - clause["start"], end - clause["start"]
    if rel_start is None or rel_start < 0 or rel_start > len(ctext):
        span = (item.get("text") or "").strip()
        idx = ctext.find(span) if span else -1
        if idx < 0:
            return 0, len(ctext), ctext
        rel_start, rel_end = idx, idx + len(span)
    for seg_start, seg_end, seg_text in _comma_segments(ctext):
        if rel_start < seg_end and rel_end > seg_start:
            return seg_start, seg_end, seg_text
    return 0, len(ctext), ctext


def _normalize_tech(span):
    cleaned = re.sub(r"\s+", " ", span.strip(" .,:;،؛-"))
    return TECH_ALIASES.get(v1.normalize_text(cleaned).lower(), cleaned)


def _clean_tech_span(span):
    s = span.strip(" .,:;،؛-")
    if not s or len(s) > 28 or len(s.split()) > 3:
        return False
    if re.search(r"بودجه|تومان|میلیون|میلیارد|ریال|ماه|هفته|روز|سال|پروژه|درگاه|پرداخت|سایت|اپلیکیشن|موبایل|تحت وب", s):
        return False
    if re.search(r"بودیم|کرده|بوده|هست|است|می ?خواه|بساز|داشتیم|داریم|شود|بشه|ولی|اما", s):
        return False
    if re.search(r"[!؟?؛;\n]|\.\s", s):
        return False
    return True


def _is_known_tech(span):
    return v1.normalize_text(span).strip().lower() in TECH_ALIASES


def guard_technologies(text, clauses, rows):
    firm_tech, hedge_tech, rejected = set(), set(), set()

    # واژه‌های شناخته‌شده مستقل از آستانه مدل پیدا می‌شوند؛
    # گذشته/رد/تردید هر کدام فقط روی بخش ویرگولیِ خودشان اثر دارند.
    for clause in clauses:
        ctext = clause["text"]
        for _, _, seg in _comma_segments(ctext):
            if not seg.strip():
                continue
            if is_rejection(seg):
                rejected |= aliases_in_text(seg)
                continue
            if is_past(seg):
                continue
            markers = _hedge_marker_starts(seg)
            for match_start, _, name in aliases_with_positions(seg):
                if any(marker < match_start for marker in markers):
                    hedge_tech.add(name)
                else:
                    firm_tech.add(name)

    for item in _field_items(rows, "technologies"):
        span = (item.get("text") or "").strip()
        if not span or not _clean_tech_span(span):
            continue
        conf = item.get("confidence", 0)
        names = aliases_in_text(span)
        if not names:
            if conf < MIN_TECH_CONF and not _is_known_tech(span):
                continue
            names = {_normalize_tech(span)}
        clause = clause_for_item(clauses, text, item)
        if clause is None:
            continue
        seg_start, _, seg = _segment_info_for_item(clause, item)
        if is_past(seg) or is_rejection(seg):
            continue
        start = item.get("start")
        if isinstance(start, int) and clause["start"] <= start <= clause["end"]:
            rel = start - clause["start"] - seg_start
        else:
            rel = seg.find(span)
        if rel >= 0:
            window = v1.normalize_text(seg[max(0, rel - 12):rel + len(span) + 8]).lower()
            if any(TECH_ALIASES.get(alias) in names and _false_tech_context(alias, window)
                   for alias in TECH_FALSE_CONTEXT):
                continue
        markers = _hedge_marker_starts(seg)
        hedged = any(marker < rel for marker in markers) if rel >= 0 else is_hedge(seg)
        for name in names:
            if hedged:
                hedge_tech.add(name)
            else:
                firm_tech.add(name)

    firm_tech -= rejected
    hedge_tech -= rejected
    doubtful = sorted(hedge_tech - firm_tech)
    all_tech = sorted(firm_tech | hedge_tech)

    if not all_tech:
        result = v1.make_result([], "missing",
                                note="هیچ فناوری قابل استنادی در بخش فعلی متن پیدا نشد.")
        result.rejected = sorted(rejected)
        return result
    if doubtful:
        result = v1.make_result(all_tech, "ambiguous", "نیاز به تأیید",
                                "درباره " + "، ".join(doubtful) + " مطمئن نیستم (با تردید ذکر شده). "
                                "این بار هم استفاده شود؟")
        result.candidate = all_tech
        result.doubtful = doubtful
        result.rejected = sorted(rejected)
        return result
    result = v1.make_result(all_tech, "extracted", "GLiNER2 + فیلتر زمینه")
    result.rejected = sorted(rejected)
    return result


# ============================================================
# ۷) گارد درگاه پرداخت (نفی و تردید بر مدل اولویت دارد)
# ============================================================

GATEWAY_NEG = re.compile(
    r"نیاز (نداریم|ندارد|ندارم|نیست)|نیازی (نیست|نداریم|ندارم|ندارد)|"
    r"لازم (نیست|نباشد|ندارد|نداریم)|الزامی نیست|اجباری نیست|"
    r"نیست|نباشد|نباشه|نداشته باشد|نداشته باشه|نداریم|ندارد|"
    r"نمی ?(خواه|خوام|خواهیم|خوایم|خواهد)|بدون (درگاه|پرداخت)|منتفی|حذف"
)
GATEWAY_POS = re.compile(
    r"نیاز (داریم|دارم|دارد|است|هست)|لازم (است|داریم|دارم|هست|داره|باشه|بشه|ه)|"
    r"الزامی|اجباری|باید|داشته باش|حتما|حتماً|ضروری|"
    r"می ?(خواه|خوام|خواهیم|خوایم|خواهد)|درخواست"
)


PAYMENT_OTHER = re.compile(r"درون\s*برنامه|درون‌برنامه|حضوری|نقدی|کارت به کارت|قسطی|دستی")
GATEWAY_HEDGE = re.compile(
    r"تصمیم نگرفت|به نتیجه نرسید|نتیجه نگرفت|مشخص نیست|معلوم نیست|نمی دانم|نمی دونم|"
    r"نمی دانیم|نمی دونیم|مطمئن نیست|هنوز تصمیم|بعدا تصمیم|بررسی می کنیم"
)


GATEWAY_CTX = re.compile(
    r"پرداخت|بانکی|آنلاین|اینترنتی|الکترونیک|کارت|شاپرک|تراکنش|خرید|وجه|شهریه|قسط"
)
PAYMENT_ONLINE_CTX = re.compile(
    r"آنلاین|اینترنتی|الکترونیک|بانکی|کارت|درگاه|شاپرک|زرین|قسطی|اقساط|دستی|نقدی|حضوری|درون"
)


def _is_gateway_clause(part):
    """بند درباره‌ی درگاه/پرداخت آنلاین است، نه درگاه ورودی ساختمان یا پرداخت حقوق."""
    if "درگاه" in part:
        return bool(GATEWAY_CTX.search(part))
    if PAYMENT_OTHER.search(part):
        return False
    if "پرداخت" not in part:
        return False
    if re.search(r"پرداخت(?:‌ها| ها)?[^.!؟]{0,25}" + PAYMENT_ONLINE_CTX.pattern, part):
        return True
    return bool(re.search(r"(?:آنلاین|اینترنتی|الکترونیک|بانکی)[^.!؟]{0,15}پرداخت", part))


def guard_payment_gateway(text, clauses, classify):
    if not any(w in text for w in ("درگاه", "پرداخت")):
        return v1.make_result(status="missing",
                              note="نیاز یا عدم نیاز به درگاه پرداخت مشخص نشده است.")
    verdicts = []
    for clause in clauses:
        part = clause["text"]
        if not _is_gateway_clause(part):
            continue
        if GATEWAY_HEDGE.search(strip_diacritics(part)):
            verdicts.append((None, "تردید در متن"))
        elif GATEWAY_NEG.search(part):
            verdicts.append((False, "نفی در متن"))
        elif is_hedge(part):
            verdicts.append((None, "تردید در متن"))
        elif GATEWAY_POS.search(part):
            verdicts.append((True, "درخواست در متن"))

    if verdicts:
        values = {v for v, _ in verdicts}
        if None in values or len(values) > 1:
            return v1.make_result(None, "ambiguous", "نیاز به تأیید",
                                  "درباره نیاز به درگاه پرداخت با تردید یا ابهام نوشته‌اید.")
        value, reason = verdicts[0]
        return v1.make_result(value, "extracted", "گارد درگاه: " + reason)

    if not any(_is_gateway_clause(c["text"]) for c in clauses):
        return v1.make_result(status="missing",
                              note="نیاز یا عدم نیاز به درگاه پرداخت مشخص نشده است.")
    cl = _first_item(classify.get("payment_gateway"))
    if cl and cl.get("confidence", 0) >= 0.60 and cl.get("label") in ("بله", "خیر"):
        return v1.make_result(cl["label"] == "بله", "extracted",
                              f"GLiNER2 classification: {cl['label']}")
    return v1.make_result(status="missing",
                          note="نیاز یا عدم نیاز به درگاه پرداخت مشخص نشده است.")


# ============================================================
# ۸) تحلیلگر GLiNER2 و خط لوله نسخه ۲
# ============================================================

class Gliner2Analyzer:
    def __init__(self, model_id: str = MODEL_ID):
        self.model_id = model_id
        self.model = None
        self.error = None

    def load(self):
        use_local = os.path.isdir(self.model_id)
        if use_local:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        from gliner2 import AutoExtractor
        self.model = AutoExtractor.from_pretrained(self.model_id, local_files_only=use_local)

    def extract_raw(self, text):
        json_out = self.model.extract_json(
            text, JSON_SCHEMA, threshold=RAW_THRESHOLD,
            include_confidence=True, include_spans=True)
        classify_out = self.model.classify_text(
            text, CLASSIFY_TASKS, include_confidence=True)
        return {"json": json_out, "classify": classify_out}


def _json_rows(raw):
    data = (raw or {}).get("json") or {}
    proposal = data.get("proposal")
    if isinstance(proposal, list):
        return [p for p in proposal if isinstance(p, dict)]
    return [proposal] if isinstance(proposal, dict) else []


def _json_row(raw):
    rows = _json_rows(raw)
    return rows[0] if rows else {}


def fallback_v1(text):
    results = v1.analyze_description(text)
    return v1.mark_unclear(text, v1.refine_results(text, results))


def analyze_proposal_v2(text, analyzer):
    if analyzer is None or analyzer.model is None:
        return fallback_v1(text)
    try:
        raw = analyzer.extract_raw(text)
    except Exception:
        return fallback_v1(text)
    rows = _json_rows(raw)
    classify = (raw or {}).get("classify") or {}
    clauses = split_clauses(text)

    results = v1.empty_proposal()
    results["project_type"] = guard_project_type(text, clauses, rows, classify)
    results["budget"], results["budget_type"] = guard_budget(text, rows, classify)
    results["duration"] = guard_duration(text, clauses, rows)
    results["technologies"] = guard_technologies(text, clauses, rows)
    results["payment_gateway"] = guard_payment_gateway(text, clauses, classify)
    return results


# ============================================================
# ۹) رابط کاربری (همان UI نسخه ۱) و اجرا
# ============================================================

def _interactive_field_cues(text):
    """Return fields explicitly referenced by a free-form interactive reply."""
    low = v1.normalize_text(v1.words_to_digits(text)).lower()
    cues = {
        "project_type": ("نوع پروژه", "نوع سایت", "وب سایت", "وبسایت", "اپلیکیشن", "فروشگاه"),
        "budget": ("بودجه", "هزینه پروژه", "مبلغ پروژه", "سرمایه پروژه"),
        "budget_type": ("نوع بودجه", "بودجه تقریبی", "بودجه قطعی", "سقف بودجه"),
        "duration": ("مدت", "زمان اجرا", "زمان تحویل", "طول پروژه"),
        "technologies": ("فناوری", "تکنولوژی", "فریم ورک", "زبان برنامه نویسی", "استک فنی"),
        "payment_gateway": ("درگاه", "پرداخت آنلاین", "پرداخت اینترنتی"),
    }
    return {field for field, phrases in cues.items() if any(x in low for x in phrases)}


def _interactive_uncertainty(text):
    low = v1.normalize_text(v1.words_to_digits(text)).lower()
    uncertain = any(x in low for x in ("شاید", "احتمالا", "احتمالاً", "ممکن است", "هنوز مشخص نیست", "هنوز معلوم نیست", "در حال بررسی"))
    alternatives = bool(re.search(r"\bیا\b", low))
    ranges = bool(re.search(r"\d+(?:\.\d+)?\s*(?:تا|الی|-)\s*\d+(?:\.\d+)?", low))
    return uncertain, alternatives, ranges


def _interactive_duration_mentions(text):
    low = v1.normalize_text(v1.words_to_digits(text))
    # words_to_digits intentionally handles number phrases, but a number before
    # «یا» may remain textual; normalize individual number words as well.
    number_words = getattr(v1, "NUMBER_WORDS", {})
    tokens = low.split()
    low = " ".join(str(number_words.get(token, token)) for token in tokens)
    unit = r"(روز|هفته|ماه|سال)"
    pair = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*(?:یا|/|\bor\b)\s*(\d+(?:\.\d+)?)\s*" + unit + r"ه?(?!\w)")
    found=[]
    for m in pair.finditer(low):
        found.extend((f"{m.group(1)} {m.group(3)}", f"{m.group(2)} {m.group(3)}"))
    pat = re.compile(r"(?<!\w)(\d+(?:\.\d+)?(?:\s*(?:تا|الی|-)\s*\d+(?:\.\d+)?)?)\s*" + unit + r"ه?(?!\w)")
    found.extend(f"{m.group(1).strip()} {m.group(2)}" for m in pat.finditer(low))
    return list(dict.fromkeys(found))


def _interactive_budget_mentions(text):
    low = v1.normalize_text(v1.words_to_digits(text))
    low = re.sub(r"(?<=\d),(?=\d)", "", low)
    vals=[]
    # Shared unit: «۴۰۰ یا ۵۰۰ میلیون تومان» means two amounts.
    shared = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*یا\s*(\d+(?:\.\d+)?)\s*(میلیارد|میلیون|هزار)?\s*(تومان|تومن|ریال)?")
    for m in shared.finditer(low):
        multiplier = v1.MONEY_MULTIPLIERS[m.group(3) or ""]
        currency = m.group(4) or ""
        for raw in (m.group(1), m.group(2)):
            amount = int(float(raw) * multiplier)
            if currency == "ریال": amount //= 10
            if amount >= 10_000 and amount not in vals: vals.append(amount)
    for m in v1.MONEY_PATTERN.finditer(low):
        val=v1.parse_answer("budget", m.group(0))
        if isinstance(val, int) and val >= 10_000 and val not in vals: vals.append(val)
    return vals


def _interactive_technology_edit(text):
    """Extract add/remove operations from each clause, not from verb position alone."""
    edit = v1.find_tech_edit(text) if hasattr(v1, "find_tech_edit") else None
    norm = v1.normalize_text(text).lower()
    delete_words = ("حذف", "بردار", "نمی خواه", "نمیخوا", "نباش", "بدون")
    add_words = ("اضافه", "بذار", "بزار", "بگذار", "استفاده کن", "جایگزین")
    if not any(w in norm for w in delete_words) or not any(w in norm for w in add_words):
        return edit

    add, remove = [], []
    # A conjunction separates the item being removed from the item being added
    # in the common Persian construction: «A را حذف کن و B را اضافه کن».
    segments = [x.strip(" ،؛") for x in re.split(r"\s+و\s+|،", text) if x.strip()]
    for segment in segments:
        names = v1.mentioned_technologies(segment)
        low = v1.normalize_text(segment).lower()
        if not names:
            continue
        if any(w in low for w in delete_words):
            remove.extend(names)
        elif any(w in low for w in add_words):
            add.extend(names)
    if add or remove:
        return v1.TechEdit(add=list(dict.fromkeys(add)), remove=list(dict.fromkeys(remove)))
    return edit


def _interactive_is_exact_unknown(text):
    """Only a standalone unknown reply skips a field; embedded clauses are analyzed."""
    norm = v1.normalize_text(v1.words_to_digits(text)).lower().strip(" .،؛!؟")
    return norm in {v1.normalize_text(x).lower() for x in v1.UNKNOWN_WORDS}


def _interactive_confirmation(text):
    low = v1.normalize_text(v1.words_to_digits(text)).lower()
    return any(x in low for x in (
        "همون", "همان", "درسته", "درست است", "تایید", "تأیید",
        "قبول دارم", "مقدار قبلی", "اشتباه نیست", "صحیحه"))


def _interactive_matches_ambiguous(name, ambiguous_value, candidate):
    if candidate is None or ambiguous_value is None:
        return False
    if isinstance(ambiguous_value, str) and " / " in ambiguous_value:
        options = [x.strip() for x in ambiguous_value.split(" / ")]
    else:
        options = [ambiguous_value]
    def key(value):
        if name == "technologies":
            return tuple(sorted(str(x).strip().lower() for x in (value if isinstance(value, list) else [value])))
        return v1.normalize_text(str(value)).lower().replace(" ", "")
    return key(candidate) in {key(x) for x in options}


def _interactive_valid_technology_values(value):
    if not isinstance(value, list) or not value:
        return False
    for item in value:
        if not isinstance(item, str) or not _clean_tech_span(item):
            return False
        low = v1.normalize_text(item).lower()
        if re.search(r"\d+\s*(?:روز|هفته|ماه|سال|تومان|تومن|ریال|میلیون|میلیارد)", low):
            return False
        if any(word in low for word in ("همون", "همان", "مدت", "پروژه", "بودجه", "درگاه", "پرداخت")):
            return False
    return True


def analyze_interactive_response(text, analyzer=None):
    """Run GLiNER2 + field guards for every free-form interactive answer."""
    # Normalize Persian number words before both GLiNER2 and rule-based guards.
    text = v1.words_to_digits(text) if "\n" not in text else "\n".join(
        v1.words_to_digits(line) for line in text.split("\n"))
    results = analyze_proposal_v2(text, analyzer)
    cues = _interactive_field_cues(text)
    # Budget category is an independent field: it can be corrected even when
    # the same sentence does not repeat the monetary amount.
    if "budget_type" in cues:
        kind = v1.parse_answer("budget_type", text)
        if kind is not None:
            results["budget_type"] = v1.make_result(kind, "extracted", text)
    uncertain, alternatives, ranges = _interactive_uncertainty(text)
    durations = _interactive_duration_mentions(text)
    if len(durations) > 1:
        results["duration"] = v1.make_result(" / ".join(durations), "ambiguous", text,
            "چند مدت متفاوت مطرح شده؛ لطفاً یک مقدار مشخص انتخاب کنید.")
    elif durations and (uncertain or ranges):
        results["duration"] = v1.make_result(durations[0], "ambiguous", text,
            "مدت تقریبی یا بازه‌ای است و نیاز به تأیید دارد.")
    elif durations and re.search(r"حداکثر|حداقل|کمتر از|بیشتر از|حدود", v1.normalize_text(text)):
        qualifier = next((q for q in ("حداکثر", "حداقل", "کمتر از", "بیشتر از", "حدود")
                          if q in v1.normalize_text(text)), "")
        results["duration"] = v1.make_result(f"{qualifier} {durations[0]}", "extracted", text,
            "قید زمانی حفظ شده است.")
    budgets = _interactive_budget_mentions(text)
    if len(budgets) > 1:
        results["budget"] = v1.make_result(" / ".join(map(str, budgets)), "ambiguous", text,
            "چند مبلغ متفاوت مطرح شده؛ لطفاً مبلغ نهایی را مشخص کنید.")
    elif budgets and (uncertain or alternatives or ranges):
        results["budget"] = v1.make_result(budgets[0], "ambiguous", text,
            "مبلغ قطعی نیست یا به‌صورت بازه بیان شده است.")
    low = v1.normalize_text(text).lower()
    if "payment_gateway" in _interactive_field_cues(text) and any(x in low for x in ("شاید", "احتمالا", "احتمالاً", "ممکن است", "هنوز مشخص نیست", "هنوز معلوم نیست")):
        results["payment_gateway"] = v1.make_result(None, "ambiguous", text, "نیاز به درگاه پرداخت قطعی نیست.")
    return results


class ProposalAnalyzerAppV2(v1.ProposalAnalyzerApp):
    def __init__(self, root, analyzer=None):
        super().__init__(
            root, analyzer=analyzer if analyzer is not None else Gliner2Analyzer())

    def analyze_worker(self, session, text):
        self.model_ready.wait()
        try:
            text = v1.words_to_digits(text) if "\n" not in text else "\n".join(
                v1.words_to_digits(line) for line in text.split("\n"))
            results, error = analyze_proposal_v2(text, self.analyzer), None
        except Exception as exc:
            try:
                results = fallback_v1(text)
            except Exception:
                results = v1.empty_proposal()
            error = str(exc)
        self.jobs.put(("analyzed", session, (results, error)))


    def handle_asking(self, text: str, command: str):
        pending = self.pending
        if pending is None:
            self.state = "review"
            self.next_step()
            return
        if greeting_reply(text):
            self.add_message(greeting_reply(text))
            self.ask(pending, intro="سؤال فعلی همچنان باز است:")
            return
        norm = v1.normalize_text(v1.words_to_digits(text)).strip()
        if norm in ("", "یعنی چی", "یعنی چه", "متوجه نشدم", "چی", "چیه", "بگو"):
            self.ask(pending, intro="سؤال فعلی همچنان باز است:")
            return
        # All free-form answers, including a standalone «نمی‌دانم», pass through
        # the GLiNER2 pipeline first. Only a standalone unknown reply is then
        # treated as an explicit unknown value; embedded clauses remain analyzable.
        try:
            parsed = analyze_interactive_response(text, self.analyzer)
        except Exception as exc:
            self.add_message("تحلیل پاسخ با خطا روبه‌رو شد؛ برای جلوگیری از ثبت اشتباه، لطفاً پاسخ را دقیق‌تر بنویسید.\n" + str(exc))
            self.ask(pending)
            return

        cues = _interactive_field_cues(text)
        applied = set()

        # Confirm or reject a pending candidate before attempting extraction.
        pending_result = self.results.get(pending)
        plain_yes = v1.parse_yes_no(text)
        if pending_result is not None and hasattr(pending_result, "candidate"):
            if plain_yes is True:
                self._store_field(
                    pending, pending_result.candidate,
                    source="تأیید کاربر", status="confirmed")
                self.next_step()
                return
            if plain_yes is False:
                self.results[pending] = self._result_without_candidate(pending)
                self.ask(pending, intro="باشه؛ مقدار درست را بنویسید:")
                return

        if _interactive_is_exact_unknown(text):
            self._store_field(pending, "نامشخص", source="پاسخ کاربر")
            self.next_step()
            return

        # Preserve structured technology-edit semantics while correctly assigning
        # each technology to its nearby add/remove instruction.
        tech_edit = _interactive_technology_edit(text)
        if tech_edit and not tech_edit.is_empty():
            current = list(getattr(self.results.get("technologies"), "value", []) or [])
            new_techs, removed = v1.apply_tech_edit(current, tech_edit,
                getattr(self.results.get("technologies"), "rejected", []))
            self._store_field("technologies", new_techs or ["نامشخص"],
                              source="اصلاح فناوری‌ها", status="confirmed")
            applied.add("technologies")
        correction_words = ("اصلاح", "اشتباه", "تغییر", "عوض", "حذف", "اضافه", "به جای", "بهجای")
        explicit_correction = any(w in norm for w in correction_words)

        # Resolve an earlier ambiguous field when the user confirms one of its
        # candidates without repeating the field label (e.g. «همون سه ماه درسته»).
        if _interactive_confirmation(text):
            for name in ("project_type", "budget", "budget_type", "duration", "technologies", "payment_gateway"):
                old = self.results.get(name)
                candidate = parsed.get(name)
                if (old is None or old.status != "ambiguous" or candidate is None
                        or candidate.status == "missing" or candidate.value is None):
                    continue
                if _interactive_matches_ambiguous(name, old.value, candidate.value):
                    self._store_field(name, candidate.value, source="تأیید مقدار مبهم قبلی",
                                      status="confirmed")
                    applied.add(name)

        # Apply only fields with textual evidence. Do not assign a labelled other-field
        # answer to the currently pending field.
        for name in ("project_type", "budget", "budget_type", "duration", "technologies", "payment_gateway"):
            result = parsed.get(name)
            if result is None or result.status == "missing" or result.value is None:
                continue
            if name not in cues or name in applied:
                continue
            if name == "technologies":
                value = result.value if isinstance(result.value, list) else []
                if not _interactive_valid_technology_values(value):
                    continue
            else:
                value = result.value
            if result.status == "ambiguous":
                old_result = self.results.get(name)
                if old_result is not None and old_result.status in ("user", "confirmed"):
                    self.add_message(
                        f"مقدار قطعی قبلیِ {v1.FIELD_LABELS[name]} حفظ شد؛ "
                        "مقدار جدید مبهم است و تا زمان تأیید جایگزین نمی‌شود.")
                    continue
                self.results[name] = v1.make_result(value, "ambiguous", text,
                    result.note or "پاسخ مبهم است؛ لطفاً مقدار نهایی را مشخص کنید.")
            else:
                self._store_field(name, value, source="تحلیل پاسخ تعاملی",
                                  status="confirmed" if explicit_correction else "user")
            applied.add(name)

        # An unlabelled answer can only be interpreted as the active field if
        # it has no explicit evidence that it belongs to another field.
        if pending not in applied and not (cues - {pending}):
            active_result = parsed.get(pending)
            if not cues and active_result is not None and active_result.status != "missing" and active_result.value is not None:
                if active_result.status == "ambiguous":
                    self.results[pending] = v1.make_result(active_result.value, "ambiguous", text,
                        active_result.note or "پاسخ مبهم است؛ لطفاً یک مقدار مشخص انتخاب کنید.")
                    applied.add(pending)
                elif pending == "technologies" and _interactive_valid_technology_values(active_result.value):
                    self._store_field(pending, active_result.value, source="تحلیل پاسخ تعاملی")
                    applied.add(pending)
                elif pending != "technologies":
                    self._store_field(pending, active_result.value, source="تحلیل پاسخ تعاملی")
                    applied.add(pending)
            direct = self._direct_pending_value(pending, text) if pending not in applied else None
            if direct is not None and pending == "technologies" and not _interactive_valid_technology_values(direct):
                direct = None
            if direct is not None:
                uncertain, alternatives, ranges = _interactive_uncertainty(text)
                if pending in ("duration", "budget") and (uncertain or alternatives or ranges):
                    vals = _interactive_duration_mentions(text) if pending == "duration" else _interactive_budget_mentions(text)
                    if len(vals) > 1 or uncertain or ranges:
                        value = " / ".join(map(str, vals)) if vals else direct
                        self.results[pending] = v1.make_result(value, "ambiguous", text,
                            "پاسخ قطعی نیست؛ لطفاً یک مقدار مشخص انتخاب کنید.")
                        applied.add(pending)
                else:
                    self._store_field(pending, direct, source="پاسخ مستقیم کاربر")
                    applied.add(pending)

        if pending in applied:
            if self.results[pending].status == "ambiguous":
                self.ask(pending, intro="⚠ پاسخ مبهم است:")
            else:
                self.next_step()
            return
        if applied:
            self.ask(pending, intro="اصلاح انجام شد؛ سؤال قبلی همچنان باز است:")
            return
        self.add_message("پاسخ را نتوانستم با اطمینان به سؤال فعلی مرتبط کنم.\n" + self._question_parts(pending)[0])
        self._set_question_quick(pending)


def ensure_gliner_interpreter():
    import importlib.util
    if (importlib.util.find_spec("gliner2")
            or not os.path.isfile(VENV_PYTHON)
            or os.environ.get("GLINER_REEXEC")):
        return
    env = dict(os.environ, GLINER_REEXEC="1")
    result = subprocess.run(
        [VENV_PYTHON, os.path.abspath(__file__), *sys.argv[1:]], env=env)
    sys.exit(result.returncode)


def main():
    if "--test" in sys.argv:
        v1.run_tests()
        run_interactive_tests()
        return
    ensure_gliner_interpreter()
    v1.load_custom_font()
    import tkinter as tk
    root = tk.Tk()
    ProposalAnalyzerAppV2(root)
    root.mainloop()


if __name__ == "__main__":
    main()
