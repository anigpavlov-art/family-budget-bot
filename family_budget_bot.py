#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Семейный бот учета финансов
Поддержка обмена рублей в тенге и учета трат
"""

import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Optional, Dict, List
import os

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
    ConversationHandler,
)

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
DATABASE_FILE = "family_budget.db"

(AWAITING_FAMILY_CHOICE, AWAITING_FAMILY_CODE, AWAITING_RUB_AMOUNT, 
 AWAITING_KZT_AMOUNT, AWAITING_EXPENSE_AMOUNT) = range(5)

EXPENSE_CATEGORIES = {
    "rent": "🏠 Аренда",
    "food": "🍕 Еда",
    "pets": "🐾 Животные",
    "communication": "📱 Связь",
    "delivery": "📦 Доставки",
    "taxi": "🚕 Такси",
    "health": "💊 Здоровье",
    "other": "💰 Прочее"
}


class Database:
    def __init__(self, db_file: str):
        self.db_file = db_file
        self.init_db()
    
    def get_connection(self):
        return sqlite3.connect(self.db_file)
    
    def init_db(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS families (
                family_id INTEGER PRIMARY KEY AUTOINCREMENT,
                family_code TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                family_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (family_id) REFERENCES families (family_id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS exchanges (
                exchange_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                family_id INTEGER,
                rub_amount REAL,
                kzt_amount REAL,
                exchange_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id),
                FOREIGN KEY (family_id) REFERENCES families (family_id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS expenses (
                expense_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                family_id INTEGER,
                amount REAL,
                category TEXT,
                expense_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (user_id),
                FOREIGN KEY (family_id) REFERENCES families (family_id)
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def create_family(self, family_code: str) -> int:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        try:
            cursor.execute('INSERT INTO families (family_code) VALUES (?)', (family_code,))
            family_id = cursor.lastrowid
            conn.commit()
            return family_id
        except sqlite3.IntegrityError:
            return None
        finally:
            conn.close()
    
    def get_family_by_code(self, family_code: str) -> Optional[int]:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT family_id FROM families WHERE family_code = ?', (family_code,))
        result = cursor.fetchone()
        conn.close()
        
        return result[0] if result else None
    
    def get_or_create_user(self, user_id: int, first_name: str, username: str = None) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT user_id, first_name, family_id FROM users WHERE user_id = ?', (user_id,))
        user = cursor.fetchone()
        
        if not user:
            cursor.execute(
                'INSERT INTO users (user_id, first_name, username) VALUES (?, ?, ?)',
                (user_id, first_name, username)
            )
            conn.commit()
            cursor.execute('SELECT user_id, first_name, family_id FROM users WHERE user_id = ?', (user_id,))
            user = cursor.fetchone()
        
        conn.close()
        return {
            'user_id': user[0],
            'first_name': user[1],
            'family_id': user[2]
        }
    
    def add_user_to_family(self, user_id: int, family_id: int):
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('UPDATE users SET family_id = ? WHERE user_id = ?', (family_id, user_id))
        
        conn.commit()
        conn.close()
    
    def add_exchange(self, user_id: int, family_id: int, rub_amount: float, kzt_amount: float):
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO exchanges (user_id, family_id, rub_amount, kzt_amount)
            VALUES (?, ?, ?, ?)
        ''', (user_id, family_id, rub_amount, kzt_amount))
        
        conn.commit()
        conn.close()
    
    def add_expense(self, user_id: int, family_id: int, amount: float, category: str):
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO expenses (user_id, family_id, amount, category)
            VALUES (?, ?, ?, ?)
        ''', (user_id, family_id, amount, category))
        
        conn.commit()
        conn.close()
    
    def get_month_statistics(self, family_id: int, year: int, month: int) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        start_date = datetime(year, month, 1)
        if month == 12:
            end_date = datetime(year + 1, 1, 1)
        else:
            end_date = datetime(year, month + 1, 1)
        
        cursor.execute('''
            SELECT SUM(rub_amount), SUM(kzt_amount)
            FROM exchanges
            WHERE family_id = ? AND exchange_date >= ? AND exchange_date < ?
        ''', (family_id, start_date, end_date))
        exchange_result = cursor.fetchone()
        total_rub = exchange_result[0] or 0
        total_kzt_from_exchange = exchange_result[1] or 0
        
        cursor.execute('''
            SELECT SUM(amount)
            FROM expenses
            WHERE family_id = ? AND expense_date >= ? AND expense_date < ?
        ''', (family_id, start_date, end_date))
        expenses_result = cursor.fetchone()
        total_expenses = expenses_result[0] or 0
        
        cursor.execute('''
            SELECT category, SUM(amount)
            FROM expenses
            WHERE family_id = ? AND expense_date >= ? AND expense_date < ?
            GROUP BY category
        ''', (family_id, start_date, end_date))
        expenses_by_category = cursor.fetchall()
        
        cursor.execute('''
            SELECT u.first_name, SUM(e.amount)
            FROM expenses e
            JOIN users u ON e.user_id = u.user_id
            WHERE e.family_id = ? AND e.expense_date >= ? AND e.expense_date < ?
            GROUP BY e.user_id
        ''', (family_id, start_date, end_date))
        expenses_by_user = cursor.fetchall()
        
        conn.close()
        
        return {
            'total_rub': total_rub,
            'total_kzt_from_exchange': total_kzt_from_exchange,
            'total_expenses': total_expenses,
            'expenses_by_category': expenses_by_category,
            'expenses_by_user': expenses_by_user
        }
    
    def get_period_statistics(self, family_id: int, days: int) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        start_date = datetime.now() - timedelta(days=days)
        
        cursor.execute('''
            SELECT SUM(rub_amount), SUM(kzt_amount)
            FROM exchanges
            WHERE family_id = ? AND exchange_date >= ?
        ''', (family_id, start_date))
        exchange_result = cursor.fetchone()
        total_rub = exchange_result[0] or 0
        total_kzt_from_exchange = exchange_result[1] or 0
        
        cursor.execute('''
            SELECT SUM(amount)
            FROM expenses
            WHERE family_id = ? AND expense_date >= ?
        ''', (family_id, start_date))
        expenses_result = cursor.fetchone()
        total_expenses = expenses_result[0] or 0
        
        cursor.execute('''
            SELECT category, SUM(amount)
            FROM expenses
            WHERE family_id = ? AND expense_date >= ?
            GROUP BY category
        ''', (family_id, start_date))
        expenses_by_category = cursor.fetchall()
        
        cursor.execute('''
            SELECT u.first_name, SUM(e.amount)
            FROM expenses e
            JOIN users u ON e.user_id = u.user_id
            WHERE e.family_id = ? AND e.expense_date >= ?
            GROUP BY e.user_id
        ''', (family_id, start_date))
        expenses_by_user = cursor.fetchall()
        
        conn.close()
        
        return {
            'total_rub': total_rub,
            'total_kzt_from_exchange': total_kzt_from_exchange,
            'total_expenses': total_expenses,
            'expenses_by_category': expenses_by_category,
            'expenses_by_user': expenses_by_user
        }
    
    def get_user_statistics(self, user_id: int, family_id: int, year: int, month: int) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        start_date = datetime(year, month, 1)
        if month == 12:
            end_date = datetime(year + 1, 1, 1)
        else:
            end_date = datetime(year, month + 1, 1)
        
        cursor.execute('''
            SELECT SUM(rub_amount), SUM(kzt_amount)
            FROM exchanges
            WHERE user_id = ? AND family_id = ? AND exchange_date >= ? AND exchange_date < ?
        ''', (user_id, family_id, start_date, end_date))
        exchange_result = cursor.fetchone()
        user_rub = exchange_result[0] or 0
        user_kzt = exchange_result[1] or 0
        
        cursor.execute('''
            SELECT SUM(amount)
            FROM expenses
            WHERE user_id = ? AND family_id = ? AND expense_date >= ? AND expense_date < ?
        ''', (user_id, family_id, start_date, end_date))
        expenses_result = cursor.fetchone()
        user_expenses = expenses_result[0] or 0
        
        cursor.execute('''
            SELECT category, SUM(amount)
            FROM expenses
            WHERE user_id = ? AND family_id = ? AND expense_date >= ? AND expense_date < ?
            GROUP BY category
        ''', (user_id, family_id, start_date, end_date))
        expenses_by_category = cursor.fetchall()
        
        conn.close()
        
        return {
            'user_rub': user_rub,
            'user_kzt': user_kzt,
            'user_expenses': user_expenses,
            'expenses_by_category': expenses_by_category
        }
    
    def get_recent_operations(self, user_id: int, family_id: int, limit: int = 10) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT 'exchange' as type, exchange_id as id, rub_amount, kzt_amount, 
                   NULL as category, exchange_date as date
            FROM exchanges
            WHERE user_id = ? AND family_id = ?
            ORDER BY exchange_date DESC
            LIMIT ?
        ''', (user_id, family_id, limit))
        exchanges = cursor.fetchall()
        
        cursor.execute('''
            SELECT 'expense' as type, expense_id as id, NULL as rub_amount, 
                   amount as kzt_amount, category, expense_date as date
            FROM expenses
            WHERE user_id = ? AND family_id = ?
            ORDER BY expense_date DESC
            LIMIT ?
        ''', (user_id, family_id, limit))
        expenses = cursor.fetchall()
        
        conn.close()
        
        all_operations = []
        
        for ex in exchanges:
            all_operations.append({
                'type': 'exchange',
                'id': ex[1],
                'rub_amount': ex[2],
                'kzt_amount': ex[3],
                'date': ex[5]
            })
        
        for exp in expenses:
            all_operations.append({
                'type': 'expense',
                'id': exp[1],
                'amount': exp[3],
                'category': exp[4],
                'date': exp[5]
            })
        
        all_operations.sort(key=lambda x: x['date'], reverse=True)
        
        return all_operations[:limit]
    
    def delete_exchange(self, exchange_id: int, user_id: int) -> bool:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM exchanges WHERE exchange_id = ? AND user_id = ?', 
                      (exchange_id, user_id))
        deleted = cursor.rowcount > 0
        
        conn.commit()
        conn.close()
        return deleted
    
    def delete_expense(self, expense_id: int, user_id: int) -> bool:
        conn = self.get_connection()
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM expenses WHERE expense_id = ? AND user_id = ?', 
                      (expense_id, user_id))
        deleted = cursor.rowcount > 0
        
        conn.commit()
        conn.close()
        return deleted


db = Database(DATABASE_FILE)


def get_main_menu_keyboard():
    keyboard = [
        [InlineKeyboardButton("🏠 Кабинет", callback_data="cabinet")],
        [InlineKeyboardButton("💱 Обмен", callback_data="exchange")],
        [InlineKeyboardButton("💸 Траты", callback_data="expenses")],
        [InlineKeyboardButton("📝 Список", callback_data="list")]
    ]
    return InlineKeyboardMarkup(keyboard)


def get_cabinet_keyboard():
    keyboard = [
        [InlineKeyboardButton("📊 Мои расходы", callback_data="my_expenses")],
        [InlineKeyboardButton("📅 Период", callback_data="period")],
        [InlineKeyboardButton("✏️ Редактировать", callback_data="edit")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    return InlineKeyboardMarkup(keyboard)


def get_period_keyboard():
    keyboard = [
        [InlineKeyboardButton("📅 Текущий месяц", callback_data="period_current_month")],
        [InlineKeyboardButton("📅 Прошлый месяц", callback_data="period_last_month")],
        [InlineKeyboardButton("📅 Выбрать месяц", callback_data="period_select_month")],
        [InlineKeyboardButton("📊 Последние 7 дней", callback_data="period_7days")],
        [InlineKeyboardButton("📊 Последние 30 дней", callback_data="period_30days")],
        [InlineKeyboardButton("◀️ Назад", callback_data="cabinet")]
    ]
    return InlineKeyboardMarkup(keyboard)


def get_categories_keyboard():
    keyboard = []
    row = []
    for key, value in EXPENSE_CATEGORIES.items():
        row.append(InlineKeyboardButton(value, callback_data=f"category_{key}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    
    keyboard.append([InlineKeyboardButton("❌ Отмена", callback_data="main_menu")])
    return InlineKeyboardMarkup(keyboard)


def generate_family_code() -> str:
    import random
    import string
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    if db_user['family_id']:
        text = f"Привет, {user.first_name}! 👋\n\nДобро пожаловать в семейный бюджет!"
        await update.message.reply_text(text, reply_markup=get_main_menu_keyboard())
    else:
        keyboard = [
            [InlineKeyboardButton("➕ Создать семью", callback_data="create_family")],
            [InlineKeyboardButton("🔗 Присоединиться к семье", callback_data="join_family")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        text = (
            f"Привет, {user.first_name}! 👋\n\n"
            "Я помогу вести учет семейных финансов.\n\n"
            "Выберите действие:"
        )
        await update.message.reply_text(text, reply_markup=reply_markup)
    
    return AWAITING_FAMILY_CHOICE


async def create_family_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    
    while True:
        family_code = generate_family_code()
        family_id = db.create_family(family_code)
        if family_id:
            break
    
    db.add_user_to_family(user.id, family_id)
    
    text = (
        f"✅ Семья создана!\n\n"
        f"Код семьи: <code>{family_code}</code>\n\n"
        f"Отправьте этот код вашему партнеру.\n"
        f"Он должен нажать 'Присоединиться к семье' и ввести код."
    )
    
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard(), parse_mode='HTML')
    return ConversationHandler.END


async def join_family_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = "Введите код семьи:"
    await query.edit_message_text(text, reply_markup=reply_markup)
    
    return AWAITING_FAMILY_CODE


async def receive_family_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    family_code = update.message.text.strip().upper()
    user = update.effective_user
    
    family_id = db.get_family_by_code(family_code)
    
    if family_id:
        db.add_user_to_family(user.id, family_id)
        text = "✅ Вы успешно присоединились к семье!"
        await update.message.reply_text(text, reply_markup=get_main_menu_keyboard())
        return ConversationHandler.END
    else:
        keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        text = "❌ Неверный код семьи. Попробуйте еще раз:"
        await update.message.reply_text(text, reply_markup=reply_markup)
        return AWAITING_FAMILY_CODE


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    text = "Главное меню:"
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard())


async def show_cabinet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    if not db_user['family_id']:
        await query.edit_message_text("Вы не состоите в семье!")
        return
    
    now = datetime.now()
    stats = db.get_month_statistics(db_user['family_id'], now.year, now.month)
    
    month_names = [
        "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
        "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
    ]
    
    text = (
        f"🏠 Кабинет\n\n"
        f"📅 {month_names[now.month - 1]} {now.year}\n\n"
        f"💱 {stats['total_rub']:.0f}₽ / {stats['total_kzt_from_exchange']:.0f}₸\n"
        f"💸 {stats['total_expenses']:.0f}₸"
    )
    
    await query.edit_message_text(text, reply_markup=get_cabinet_keyboard())


async def show_my_expenses(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    if not db_user['family_id']:
        await query.edit_message_text("Вы не состоите в семье!")
        return
    
    now = datetime.now()
    stats = db.get_user_statistics(user.id, db_user['family_id'], now.year, now.month)
    
    month_names = [
        "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
        "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
    ]
    
    text = (
        f"📊 Мои расходы\n\n"
        f"📅 {month_names[now.month - 1]} {now.year}\n\n"
        f"💱 Обмен: {stats['user_rub']:.0f}₽ / {stats['user_kzt']:.0f}₸\n"
        f"💸 Траты: {stats['user_expenses']:.0f}₸\n\n"
    )
    
    if stats['expenses_by_category']:
        text += "По категориям:\n"
        for category, amount in stats['expenses_by_category']:
            cat_name = EXPENSE_CATEGORIES.get(category, category)
            text += f"{cat_name}: {amount:.0f}₸\n"
    
    keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="cabinet")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(text, reply_markup=reply_markup)


async def show_period_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    text = "Выберите период:"
    await query.edit_message_text(text, reply_markup=get_period_keyboard())


async def handle_period_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    period_type = query.data.replace("period_", "")
    
    now = datetime.now()
    month_names = [
        "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
        "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
    ]
    
    if period_type == "current_month":
        stats = db.get_month_statistics(db_user['family_id'], now.year, now.month)
        period_name = f"{month_names[now.month - 1]} {now.year}"
    elif period_type == "last_month":
        last_month = now.month - 1 if now.month > 1 else 12
        last_year = now.year if now.month > 1 else now.year - 1
        stats = db.get_month_statistics(db_user['family_id'], last_year, last_month)
        period_name = f"{month_names[last_month - 1]} {last_year}"
    elif period_type == "7days":
        stats = db.get_period_statistics(db_user['family_id'], 7)
        period_name = "Последние 7 дней"
    elif period_type == "30days":
        stats = db.get_period_statistics(db_user['family_id'], 30)
        period_name = "Последние 30 дней"
    elif period_type == "select_month":
        text = "Функция в разработке"
        keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="period")]]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return
    
    text = (
        f"📊 Статистика\n\n"
        f"📅 {period_name}\n\n"
        f"💱 {stats['total_rub']:.0f}₽ / {stats['total_kzt_from_exchange']:.0f}₸\n"
        f"💸 {stats['total_expenses']:.0f}₸\n\n"
    )
    
    if stats['expenses_by_category']:
        text += "По категориям:\n"
        for category, amount in stats['expenses_by_category']:
            cat_name = EXPENSE_CATEGORIES.get(category, category)
            text += f"{cat_name}: {amount:.0f}₸\n"
        text += "\n"
    
    if stats['expenses_by_user']:
        text += "По членам семьи:\n"
        for name, amount in stats['expenses_by_user']:
            text += f"{name}: {amount:.0f}₸\n"
    
    keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="period")]]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def show_edit_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    operations = db.get_recent_operations(user.id, db_user['family_id'], limit=5)
    
    if not operations:
        text = "У вас пока нет операций"
        keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="cabinet")]]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return
    
    text = "✏️ Последние операции:\n\n"
    keyboard = []
    
    for op in operations:
        date = datetime.fromisoformat(op['date']).strftime("%d.%m %H:%M")
        if op['type'] == 'exchange':
            text += f"💱 {op['rub_amount']:.0f}₽ → {op['kzt_amount']:.0f}₸ ({date})\n"
            keyboard.append([InlineKeyboardButton(
                f"❌ Удалить обмен от {date}",
                callback_data=f"delete_exchange_{op['id']}"
            )])
        else:
            cat_name = EXPENSE_CATEGORIES.get(op['category'], op['category'])
            text += f"💸 {cat_name}: {op['amount']:.0f}₸ ({date})\n"
            keyboard.append([InlineKeyboardButton(
                f"❌ Удалить трату от {date}",
                callback_data=f"delete_expense_{op['id']}"
            )])
    
    keyboard.append([InlineKeyboardButton("◀️ Назад", callback_data="cabinet")])
    
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def handle_delete_operation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    data = query.data.split("_")
    operation_type = data[1]
    operation_id = int(data[2])
    
    if operation_type == "exchange":
        deleted = db.delete_exchange(operation_id, user.id)
    else:
        deleted = db.delete_expense(operation_id, user.id)
    
    if deleted:
        await query.answer("✅ Удалено", show_alert=True)
    else:
        await query.answer("❌ Ошибка удаления", show_alert=True)
    
    await show_edit_menu(update, context)


async def start_exchange(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    if not db_user['family_id']:
        await query.edit_message_text("Вы не состоите в семье!")
        return ConversationHandler.END
    
    keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_exchange")]]
    text = "💱 Обмен валюты\n\nВведите сумму в рублях:"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    
    return AWAITING_RUB_AMOUNT


async def receive_rub_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        rub_amount = float(update.message.text.replace(",", "."))
        context.user_data['rub_amount'] = rub_amount
        
        keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_exchange")]]
        text = f"💱 Обмен: {rub_amount:.0f}₽ → ?\n\nВведите сумму в тенге:"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        
        return AWAITING_KZT_AMOUNT
    except ValueError:
        keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_exchange")]]
        text = "Пожалуйста, введите корректное число:"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return AWAITING_RUB_AMOUNT


async def receive_kzt_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        kzt_amount = float(update.message.text.replace(",", "."))
        rub_amount = context.user_data.get('rub_amount')
        
        context.user_data['kzt_amount'] = kzt_amount
        
        keyboard = [
            [InlineKeyboardButton("✅ Сохранить", callback_data="confirm_exchange")],
            [InlineKeyboardButton("❌ Отмена", callback_data="cancel_exchange")]
        ]
        text = f"💱 Обмен: {rub_amount:.0f}₽ → {kzt_amount:.0f}₸\n\nСохранить?"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        
        return ConversationHandler.END
    except ValueError:
        keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_exchange")]]
        text = "Пожалуйста, введите корректное число:"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return AWAITING_KZT_AMOUNT


async def confirm_exchange(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    rub_amount = context.user_data.get('rub_amount')
    kzt_amount = context.user_data.get('kzt_amount')
    
    db.add_exchange(user.id, db_user['family_id'], rub_amount, kzt_amount)
    
    text = f"✅ Обмен сохранён: {rub_amount:.0f}₽ → {kzt_amount:.0f}₸"
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard())
    
    context.user_data.clear()


async def cancel_exchange(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    context.user_data.clear()
    text = "❌ Обмен отменён"
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard())


async def start_expense(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    if not db_user['family_id']:
        await query.edit_message_text("Вы не состоите в семье!")
        return ConversationHandler.END
    
    text = "💸 Выберите категорию:"
    await query.edit_message_text(text, reply_markup=get_categories_keyboard())


async def receive_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    category = query.data.replace("category_", "")
    context.user_data['expense_category'] = category
    
    cat_name = EXPENSE_CATEGORIES.get(category, category)
    
    keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_expense")]]
    text = f"💸 Категория: {cat_name}\n\nВведите сумму в тенге:"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    
    return AWAITING_EXPENSE_AMOUNT


async def receive_expense_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        amount = float(update.message.text.replace(",", "."))
        category = context.user_data.get('expense_category')
        cat_name = EXPENSE_CATEGORIES.get(category, category)
        
        context.user_data['expense_amount'] = amount
        
        keyboard = [
            [InlineKeyboardButton("✅ Сохранить", callback_data="confirm_expense")],
            [InlineKeyboardButton("❌ Отмена", callback_data="cancel_expense")]
        ]
        text = f"💸 {cat_name}: {amount:.0f}₸\n\nСохранить?"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        
        return ConversationHandler.END
    except ValueError:
        keyboard = [[InlineKeyboardButton("❌ Отмена", callback_data="cancel_expense")]]
        text = "Пожалуйста, введите корректное число:"
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
        return AWAITING_EXPENSE_AMOUNT


async def confirm_expense(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    db_user = db.get_or_create_user(user.id, user.first_name, user.username)
    
    amount = context.user_data.get('expense_amount')
    category = context.user_data.get('expense_category')
    cat_name = EXPENSE_CATEGORIES.get(category, category)
    
    db.add_expense(user.id, db_user['family_id'], amount, category)
    
    text = f"✅ Трата сохранена: {cat_name} {amount:.0f}₸"
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard())
    
    context.user_data.clear()


async def cancel_expense(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    context.user_data.clear()
    text = "❌ Трата отменена"
    await query.edit_message_text(text, reply_markup=get_main_menu_keyboard())


async def show_list_placeholder(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    text = "📝 Функция 'Список' будет добавлена позже"
    keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    context.user_data.clear()
    await start_command(update, context)
    return ConversationHandler.END


async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Update {update} caused error {context.error}")


def main():
    application = Application.builder().token(BOT_TOKEN).build()
    
    family_setup_handler = ConversationHandler(
        entry_points=[CommandHandler("start", start_command)],
        states={
            AWAITING_FAMILY_CHOICE: [
                CallbackQueryHandler(create_family_callback, pattern="^create_family$"),
                CallbackQueryHandler(join_family_callback, pattern="^join_family$")
            ],
            AWAITING_FAMILY_CODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_family_code)
            ]
        },
        fallbacks=[CallbackQueryHandler(cancel, pattern="^cancel$")],
        allow_reentry=True
    )
    
    exchange_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(start_exchange, pattern="^exchange$")],
        states={
            AWAITING_RUB_AMOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_rub_amount)
            ],
            AWAITING_KZT_AMOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_kzt_amount)
            ]
        },
        fallbacks=[
            CallbackQueryHandler(cancel_exchange, pattern="^cancel_exchange$"),
            CallbackQueryHandler(confirm_exchange, pattern="^confirm_exchange$")
        ],
        allow_reentry=True
    )
    
    expense_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(start_expense, pattern="^expenses$")],
        states={
            AWAITING_EXPENSE_AMOUNT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_expense_amount)
            ]
        },
        fallbacks=[
            CallbackQueryHandler(cancel_expense, pattern="^cancel_expense$"),
            CallbackQueryHandler(confirm_expense, pattern="^confirm_expense$"),
            CallbackQueryHandler(receive_category, pattern="^category_")
        ],
        allow_reentry=True
    )
    
    application.add_handler(family_setup_handler)
    application.add_handler(exchange_handler)
    application.add_handler(expense_handler)
    
    application.add_handler(CallbackQueryHandler(show_main_menu, pattern="^main_menu$"))
    application.add_handler(CallbackQueryHandler(show_cabinet, pattern="^cabinet$"))
    application.add_handler(CallbackQueryHandler(show_my_expenses, pattern="^my_expenses$"))
    application.add_handler(CallbackQueryHandler(show_period_menu, pattern="^period$"))
    application.add_handler(CallbackQueryHandler(handle_period_selection, pattern="^period_"))
    application.add_handler(CallbackQueryHandler(show_edit_menu, pattern="^edit$"))
    application.add_handler(CallbackQueryHandler(handle_delete_operation, pattern="^delete_"))
    application.add_handler(CallbackQueryHandler(show_list_placeholder, pattern="^list$"))
    
    application.add_error_handler(error_handler)
    
    logger.info("Бот запущен!")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
