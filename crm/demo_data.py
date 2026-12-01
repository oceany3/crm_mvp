ADMINISTRATOR = {"full_name": "Анна Соколова", "phone": "+7 000 000-00-01"}
CLIENT = {"full_name": "Мария Волкова", "phone": "+7 000 000-00-02"}
INSTRUCTOR = {"full_name": "Илья Орлов", "phone": "+7 000 000-00-05"}
EXTRA_INSTRUCTORS = {
    "lesina": {"full_name": "Виктория Лесина", "phone": "+7 (900) 000-10-11"},
    "savin": {"full_name": "Дмитрий Савин", "phone": "+7 (900) 000-10-12"},
    "mironova": {"full_name": "Алина Миронова", "phone": "+7 (900) 000-10-13"},
}

# Время московское. Имена ключей сохраняют связь с уже загруженными слотами.
SLOTS = {
    "morning": {
        "start": "2026-12-05T11:00",
        "duration_minutes": 60,
        "service": "Индивидуальное занятие",
    },
    "noon": {
        "start": "2026-12-05T12:00",
        "duration_minutes": 60,
        "service": "Индивидуальное занятие",
    },
    "lesina-05": {"instructor": "lesina", "start": "2026-12-05T10:00"},
    "savin-05": {"instructor": "savin", "start": "2026-12-05T13:30"},
    "mironova-06": {"instructor": "mironova", "start": "2026-12-06T10:00"},
    "lesina-06": {"instructor": "lesina", "start": "2026-12-06T11:30"},
    "savin-08": {"instructor": "savin", "start": "2026-12-08T14:00"},
    "lesina-12": {"instructor": "lesina", "start": "2026-12-12T12:00"},
    "savin-12": {"instructor": "savin", "start": "2026-12-12T13:30"},
    "mironova-13": {"instructor": "mironova", "start": "2026-12-13T11:00"},
    "lesina-19": {"instructor": "lesina", "start": "2026-12-19T10:00"},
    "savin-19": {"instructor": "savin", "start": "2026-12-19T12:00"},
    "mironova-26": {"instructor": "mironova", "start": "2026-12-26T11:30"},
    "lesina-jan-03": {"instructor": "lesina", "start": "2027-01-03T12:00"},
}
