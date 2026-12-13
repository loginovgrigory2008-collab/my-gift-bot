import os
import threading
from flask import Flask
import bot

app = Flask(__name__)

@app.route('/', methods=['GET'])
def home():
    return "OK", 200

def run_bot():
    token = os.getenv("BOT_TOKEN")
    print(f"=== ДЛИНА ТОКЕНА: {len(token) if token else 'ТОКЕН НЕ НАЙДЕН'} ===")
    import asyncio
    try:
        asyncio.run(bot.main())
        print("=== БОТ УСПЕШНО ЗАВЕРШИЛ РАБОТУ ===")
    except Exception as e:
        print(f"!!! ОШИБКА В БОТЕ: {e} !!!")

if __name__ == "__main__":
    print("=== ЗАПУСК FLASK ===")
    bot_thread = threading.Thread(target=run_bot)
    bot_thread.daemon = True
    bot_thread.start()
    
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)
