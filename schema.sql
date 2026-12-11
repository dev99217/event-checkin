-- Типы мероприятий (уникальное название)
CREATE TABLE IF NOT EXISTS event_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

-- Мероприятия: тип + дата
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type_id INTEGER NOT NULL REFERENCES event_types(id),
    event_date TEXT NOT NULL,          -- ISO: YYYY-MM-DD
    UNIQUE(type_id, event_date)
);

-- Посетители мероприятия
CREATE TABLE IF NOT EXISTS visitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    last_name TEXT NOT NULL,
    first_name TEXT,
    middle_name TEXT,
    check_amount REAL NOT NULL DEFAULT 0,
    file_url TEXT
);

-- Учётные записи приложения (admin / user)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user'   -- 'admin' | 'user'
);