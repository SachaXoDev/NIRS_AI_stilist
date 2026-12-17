"""Презентация для защиты КТ-3: 12 STOREEZ | AI LOOKBOOK, светлая тема.

Собирается из тех же примитивов, что и create_presentation.py (единый стиль).
Видео демонстрации вставляется файлом: --video (по умолчанию ~/Desktop/demo_kt3_fast.mp4).

    python create_presentation_kt3.py --video ~/Desktop/demo_kt3_fast.mp4
"""
import argparse
import subprocess
from io import BytesIO
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from create_presentation import DAY, FONT, LEFT, RIGHT, WIDTH, box, heading, label, notes, rgb, text

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "AI_Stylist_Presentation_KT3.pptx"
DEFAULT_VIDEO = Path.home() / "Desktop" / "demo_kt3_fast.mp4"
TOTAL = 8


def new_slide(prs, number, section, theme=DAY):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(theme.canvas)
    label(slide, LEFT, 0.25, 1.48, "12 STOREEZ", theme.ink)
    box(slide, 1.95, 0.29, 0.013, 0.16, theme.edge)
    label(slide, 2.11, 0.25, 2.25, "AI LOOKBOOK", theme.muted)
    text(slide, RIGHT - 4.5, 0.25, 4.5, 0.24, section, 10.5, theme.muted,
         bold=True, tracking=85, align=PP_ALIGN.RIGHT)
    box(slide, 0, 0.71, WIDTH, 0.012, theme.edge)
    box(slide, LEFT, 7.04, RIGHT - LEFT, 0.012, theme.edge)
    text(slide, LEFT, 7.10, 6.7, 0.26, "НИРС 2026  /  ЗАЩИТА КТ-3", 9.5, theme.muted, tracking=85)
    text(slide, RIGHT - 1.4, 7.10, 1.4, 0.26, f"{number:02d} / {TOTAL:02d}", 10, theme.muted,
         tracking=75, align=PP_ALIGN.RIGHT)
    return slide


def tile(slide, theme, x, y, w, h, number, title, description):
    box(slide, x, y, w, h, theme.panel, theme.edge)
    text(slide, x + 0.14, y + 0.12, 0.5, 0.26, number, 11, theme.muted, bold=True, tracking=60)
    text(slide, x + 0.14, y + 0.40, w - 0.28, 0.34, title, 14.5, theme.ink, bold=True)
    text(slide, x + 0.14, y + 0.78, w - 0.28, h - 0.90, description, 11.4, theme.muted)


def arrow(slide, theme, x, y):
    text(slide, x, y, 0.22, 0.36, "→", 13, theme.ink, align=PP_ALIGN.CENTER)


def slide_cover(prs):
    t = DAY
    s = new_slide(prs, 1, "ПЕРСОНАЛЬНЫЙ СТИЛИСТ")
    label(s, LEFT, 1.32, 6.0, "НИРС 2026  /  МГТУ ИМ. Н. Э. БАУМАНА", t.muted)
    text(s, LEFT, 1.70, 8.6, 1.30, "12 STOREEZ\nAI LOOKBOOK", 44, t.ink, bold=True)
    text(s, LEFT, 3.20, 8.2, 0.90,
         "Персональный стилист, который собирает образы\nиз вещей, которые у человека уже есть",
         19, t.muted)
    box(s, LEFT, 4.35, 3.05, 0.012, t.edge)
    for i, (tag, value) in enumerate((
        ("КОНТРОЛЬНАЯ ТОЧКА", "КТ-3"),
        ("РЕГЛАМЕНТ", "7 минут"),
        ("ДЕМОНСТРАЦИЯ", "видео, 2:59"),
    )):
        x = LEFT + i * 2.95
        label(s, x, 4.55, 2.75, tag, t.muted)
        text(s, x, 4.84, 2.75, 0.40, value, 17, t.ink, bold=True)
    box(s, LEFT, 5.65, RIGHT - LEFT, 0.90, t.fill, t.edge)
    text(s, LEFT + 0.22, 5.80, RIGHT - LEFT - 0.44, 0.60,
         "Ходина Александра — интерфейс и продукт   ·   Рыбин Матвей — поиск и RAG   ·   "
         "Баринов Егор — сервер и модели", 13.4, t.ink)
    notes(s, "20 секунд. Учебный проект НИРС, не официальный сервис бренда.\n\n"
             "Одна фраза: мы не продаём одежду — стилист собирает образы из того, что у человека уже есть.\n\n"
             "Дальше: что сделано с прошлой точки, как устроен конвейер, живая демонстрация, цифры проверки.")


def slide_done(prs):
    t = DAY
    s = new_slide(prs, 2, "ПРОДУКТ")
    heading(s, t, "Стилист, который работает с вашим гардеробом",
            "Не продаёт одежду — собирает образы из того, что у вас уже есть")
    columns = (
        (LEFT, "ПРОБЛЕМА",
         "До 70% гардероба лежит без дела: вещи забываются, а повод и погода меняются. "
         "Каталог магазина не подскажет, что собрать из того, что уже есть."),
        (6.87, "РЕШЕНИЕ",
         "Стилист оцифровывает гардероб и собирает образы только из ваших вещей: объясняет выбор, "
         "правит по одной вещи, учитывает погоду и повод."),
    )
    for x, tag, description in columns:
        box(s, x, 2.22, 6.05, 1.52, t.panel, t.edge)
        label(s, x + 0.18, 2.40, 5.69, tag, t.muted)
        text(s, x + 0.18, 2.72, 5.69, 0.86, description, 13.2, t.ink)
    label(s, LEFT, 4.02, 6.0, "ЧТО УМЕЕТ", t.muted)
    chips = (
        "Разговор и совет", "Образ по поводу", "Точечная правка", "Погода по геолокации",
        "Поиск по фото", "Распознавание вещи и бирки", "Гардероб, диалоги и избранное на сервере",
    )
    for i, chip in enumerate(chips):
        row, col = divmod(i, 4)
        x = LEFT + col * 3.05
        y = 4.36 + row * 0.72
        box(s, x, y, 2.87, 0.56, t.fill, t.edge)
        text(s, x + 0.14, y, 2.59, 0.56, chip, 11.8, t.ink)
    box(s, LEFT, 6.18, RIGHT - LEFT, 0.50, t.ink)
    text(s, LEFT + 0.18, 6.18, RIGHT - LEFT - 0.36, 0.50,
         "Мы не продаём одежду — мы помогаем носить то, что уже есть.", 14.2, t.on_accent, bold=True)
    notes(s, "40 секунд. Рассказать продукт целиком, как будто впервые.\n\n"
             "Проблема: вещи забываются, повод и погода меняются. Решение: стилист работает только с вашим гардеробом.\n\n"
             "Дальше быстро назвать возможности, не читая каждую: разговор, образ, правка, погода, фото, распознавание, хранение.\n\n"
             "Если спросят про платья: в гардеробе нет слота для цельных вещей, поэтому стилист честно говорит об этом.")


def slide_pipeline(prs):
    t = DAY
    s = new_slide(prs, 3, "КОНВЕЙЕР СИСТЕМЫ")
    heading(s, t, "Как работает система", "Десять шагов от входа до карточки образа")
    steps = (
        ("01", "Вход", "Аккаунт или гость,\nпропуск в запросах"),
        ("02", "Гардероб", "Снимок вещей\nна сервере"),
        ("03", "Индекс", "BM25 + вектор\n+ CLIP по фото"),
        ("04", "Разбор запроса", "Повод, погода,\nявные требования"),
        ("05", "Кандидаты", "Поиск по слотам\nгардероба"),
        ("06", "Модель", "Выбирает ID вещей\nи пишет комментарий"),
        ("07", "Проверка", "Слоты, погода,\nповод, подмена"),
        ("08", "Сборка", "Карточка образа\nи объяснение"),
        ("09", "Выдача", "Поток в чат:\nэтапы → текст → карточка"),
        ("10", "Правка и фото", "Правка по ID вещей,\nпоиск по фото"),
    )
    width, gap = 2.24, 0.22
    for i, (number, title, description) in enumerate(steps):
        row, col = divmod(i, 5)
        x = LEFT + col * (width + gap)
        y = 2.28 + row * 2.16
        tile(s, t, x, y, width, 1.62, number, title, description)
        if col < 4:
            arrow(s, t, x + width, y + 0.62)
    text(s, LEFT, 6.72, RIGHT - LEFT, 0.30,
         "Если основная модель недоступна, чат отвечает запасной локальной моделью — ответ помечается в карточке.",
         12.2, t.muted)
    notes(s, "60 секунд. Вести пальцем по шагам, не читать подписи целиком.\n\n"
             "Ключевая мысль: модель только выбирает ID вещей, а собирает и проверяет образ сервер — "
             "поэтому в карточке не бывает вещей, которых нет в гардеробе.\n\n"
             "Шаги 1–5 — подготовка данных, 6–9 — ответ, 10 — точечная правка и поиск по фото.")


def slide_request(prs):
    t = DAY
    s = new_slide(prs, 4, "КОНВЕЙЕР: ОДИН ЗАПРОС")
    heading(s, t, "Один запрос по шагам", "«Подбери лаконичный образ для деловой встречи в офисе»")
    rows = (
        ("ЧТО ПРИШЛО", "Текст запроса, снимок гардероба (50 вещей), история диалога, погода из панели."),
        ("ЧТО НАШЁЛ ПОИСК", "Фильтр по поводу и погоде → гибридный поиск (BM25 + вектор + CLIP) → кандидаты по слотам."),
        ("ЧТО ВЫБРАЛА МОДЕЛЬ", "Конкретные ID вещей и комментарий стилиста. Если ответ не проходит проверку — модель исправляет его."),
        ("ЧТО ПРОВЕРИЛ СЕРВЕР", "Закрыты ли обязательные слоты, подходит ли вещь под погоду и повод, не подменена ли вещь."),
        ("ЧТО УВИДЕЛ ЧЕЛОВЕК", "Карточка образа с вещами, объяснение выбора и этапы работы в чате."),
    )
    for i, (tag, description) in enumerate(rows):
        y = 2.25 + i * 0.86
        box(s, LEFT, y, RIGHT - LEFT, 0.72, t.panel if i % 2 == 0 else t.fill, t.edge)
        label(s, LEFT + 0.18, y + 0.24, 2.55, tag, t.muted)
        text(s, LEFT + 2.95, y, RIGHT - LEFT - 3.15, 0.72, description, 13.2, t.ink)
    box(s, LEFT, 6.62, RIGHT - LEFT, 0.42, t.ink)
    text(s, LEFT + 0.16, 6.62, RIGHT - LEFT - 0.32, 0.42,
         "«Замени обувь, остальное оставь» меняет только обувь: сервер помнит ID вещей прошлой карточки.",
         12.6, t.on_accent)
    notes(s, "60 секунд. Это тот же конвейер, но на конкретном примере.\n\n"
             "Если спросят, почему нельзя просто спросить модель: модель не знает гардероб и может выдумать вещь — "
             "поэтому она выбирает только из найденных ID, а сервер проверяет результат.\n\n"
             "Правка по ID — поэтому меняется одна вещь, а не весь образ.")


def slide_demo(prs, video, poster):
    t = DAY
    s = new_slide(prs, 8, "ЖИВАЯ ДЕМОНСТРАЦИЯ")
    heading(s, t, "Демонстрация", "Гость → чат → фото → новая вещь → аккаунт")
    if video and poster:
        s.shapes.add_movie(str(video), Inches(LEFT), Inches(2.05), Inches(9.6), Inches(4.55),
                           poster_frame_image=BytesIO(poster), mime_type="video/mp4")
        text(s, 10.45, 2.15, 2.35, 0.34, "ЧТО ПОКАЗАНО", 10.5, t.muted, bold=True, tracking=110)
        for i, line in enumerate((
            "Разговор и совет",
            "Образ и правка обуви",
            "Погода по геолокации",
            "Поиск по фото",
            "Новая вещь с биркой",
            "Образ с новой вещью",
            "Вход и данные с сервера",
        )):
            text(s, 10.45, 2.62 + i * 0.44, 2.35, 0.34, line, 12.2, t.ink)
    else:
        box(s, LEFT, 2.05, RIGHT - LEFT, 4.55, t.fill, t.edge)
        text(s, LEFT + 0.3, 4.05, RIGHT - LEFT - 0.6, 0.5,
             "Вставьте видео демонстрации (demo_kt3_fast.mp4) на этот слайд", 16, t.muted, align=PP_ALIGN.CENTER)
    notes(s, "3 минуты. Запустить видео и комментировать по ходу, не читая.\n\n"
             "Что говорить по ходу: стилист умеет просто разговаривать; по поводу собирает образ только из гардероба; "
             "правка меняет одну вещь; погода — условие, а не текст; по фото находит похожие вещи; "
             "новую вещь достаточно сфотографировать; всё хранится на сервере.\n\n"
             "Если видео не запустится — открыть файл с рабочего стола отдельно.")


def slide_numbers(prs):
    t = DAY
    s = new_slide(prs, 5, "ЦИФРЫ ПРОВЕРКИ")
    heading(s, t, "Что проверено", "Тесты, реальные фотографии и живой прогон")
    rows = (
        ("Тесты и сборка", "Полный набор тестов сервера и сборка интерфейса проходят"),
        ("24 реальных фото", "13 распознано, 11 помечены как цельные вещи, молчаливых отказов нет"),
        ("18 современных фото", "16 распознано верно, 2 — понятный отказ без выдумывания"),
        ("Живой прогон", "6 сценариев защиты на полной капсуле — PASS, 17 секунд"),
        ("Запасная модель", "При сбое основной чат отвечает локальной моделью, ответ помечается"),
    )
    for i, (tag, value) in enumerate(rows):
        y = 2.25 + i * 0.82
        box(s, LEFT, y, RIGHT - LEFT, 0.68, t.panel if i % 2 == 0 else t.fill, t.edge)
        text(s, LEFT + 0.18, y, 3.05, 0.68, tag, 14.2, t.ink, bold=True)
        text(s, LEFT + 3.40, y, RIGHT - LEFT - 3.60, 0.68, value, 13.2, t.muted)
    notes(s, "40 секунд. Не читать таблицу — назвать три цифры.\n\n"
             "Главное: на реальных фотографиях нет молчаливых отказов — если вещь распознать нельзя, "
             "стилист говорит почему.\n\n"
             "Если спросят про музейный набор: это тестовые снимки The Met (CC0), в продукте их нет.")


def slide_next(prs):
    t = DAY
    s = new_slide(prs, 6, "ЧТО ДАЛЬШЕ")
    heading(s, t, "План после защиты", "То, что не успели сделать осознанно")
    items = (
        ("01", "Платья и цельные вещи", "Отдельная категория в гардеробе и поиске вместо честного отказа."),
        ("02", "Набор современных фото", "Снимки в репозитории: сейчас лежат только описание и отчёт."),
        ("03", "Поиск по фото с моделью", "Сейчас ответ шаблонный — подключить модель к формулировке."),
        ("04", "Забытые вещи и капсула на сезон", "Показать вещи, которые давно не носились, и собрать из них образы."),
        ("05", "Экспорт карточки образа", "Сохранение образа в PNG или PDF."),
    )
    for i, (number, title, description) in enumerate(items):
        y = 2.22 + i * 0.86
        box(s, LEFT, y, RIGHT - LEFT, 0.72, t.panel if i % 2 == 0 else t.fill, t.edge)
        text(s, LEFT + 0.18, y, 0.5, 0.72, number, 12, t.muted, bold=True, tracking=60)
        text(s, LEFT + 0.85, y, 3.55, 0.72, title, 14.2, t.ink, bold=True)
        text(s, LEFT + 4.55, y, RIGHT - LEFT - 4.75, 0.72, description, 13.0, t.muted)
    notes(s, "30 секунд. Одна фраза: мы не добавляли то, что не успеем проверить.\n\n"
             "Если спросят, почему не сделали сразу: приоритет был у защиты данных и точности распознавания.")


def slide_team(prs):
    t = DAY
    s = new_slide(prs, 7, "КОМАНДА И СТАТУС")
    heading(s, t, "Кто сделал проект")
    members = (
        ("АХ", "Александра Ходина", "FRONTEND & PRODUCT LEAD", "Сценарии и дизайн, React-интерфейс, интеграция чата."),
        ("МР", "Матвей Рыбин", "RAG & SEARCH ENGINEER", "Индексация гардероба, гибридный поиск, визуальные эмбеддинги."),
        ("ЕБ", "Егор Баринов", "BACKEND & LLM ENGINEER", "FastAPI, вход и хранение, оркестрация поиска и моделей."),
    )
    for i, (monogram, name, role, description) in enumerate(members):
        x = LEFT + i * 4.14
        box(s, x, 1.92, 3.86, 2.05, t.panel, t.edge)
        circle = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x + 0.18), Inches(2.10), Inches(0.43), Inches(0.43))
        circle.fill.solid()
        circle.fill.fore_color.rgb = rgb("E5DFD5")
        circle.line.fill.background()
        text(s, x + 0.18, 2.10, 0.43, 0.43, monogram, 10.5, t.ink, bold=True, align=PP_ALIGN.CENTER)
        text(s, x + 0.18, 2.66, 3.50, 0.40, name, 19, t.ink, bold=True)
        label(s, x + 0.18, 3.09, 3.50, role, t.muted)
        text(s, x + 0.18, 3.42, 3.50, 0.46, description, 12.2, t.muted)

    label(s, LEFT, 4.32, 6.0, "ЧТО ВХОДИТ В ПРОДУКТ", t.muted)
    for i, (tag, detail) in enumerate((
        ("ИНТЕРФЕЙС", "Чат, гардероб, лукбук, мобильная вёрстка, светлая и тёмная темы."),
        ("ПОИСК", "Индекс гардероба, гибридный поиск, поиск по фото, распознавание вещи."),
        ("СЕРВЕР", "Вход и хранение данных, оркестрация, модели, потоковая выдача."),
    )):
        y = 4.66 + i * 0.68
        box(s, LEFT, y, RIGHT - LEFT, 0.012, t.edge)
        text(s, LEFT + 0.15, y + 0.12, 2.4, 0.46, tag, 12.5, t.ink, bold=True, tracking=60)
        text(s, LEFT + 2.85, y + 0.12, RIGHT - LEFT - 3.0, 0.46, detail, 13.4, t.muted)
    box(s, LEFT, 6.62, RIGHT - LEFT, 0.012, t.edge)
    notes(s, "20 секунд. Поблагодарить команду и перейти к демонстрации.\n\n"
             "Если спросят, кто за что отвечает: интерфейс — Ходина, поиск и распознавание — Рыбин, сервер и модели — Баринов.\n\n"
             "Если останется время — показать живой сайт вместо видео.")


def build(output=DEFAULT_OUTPUT, video=DEFAULT_VIDEO):
    prs = Presentation()
    prs.slide_width = Inches(WIDTH)
    prs.slide_height = Inches(7.5)
    poster = None
    if video and Path(video).exists():
        poster = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-ss", "8", "-i", str(video), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            check=True, capture_output=True).stdout
    slide_cover(prs)
    slide_done(prs)
    slide_pipeline(prs)
    slide_request(prs)
    slide_numbers(prs)
    slide_next(prs)
    slide_team(prs)
    slide_demo(prs, video if poster else None, poster)
    prs.save(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Собрать презентацию КТ-3")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--video", type=Path, default=DEFAULT_VIDEO)
    args = parser.parse_args()
    print(build(args.output, args.video))
