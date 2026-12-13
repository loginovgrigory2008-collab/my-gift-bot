import os
import threading
import asyncio
from flask import Flask
import bot

app = Flask(__name__)

@app.route('/', methods=['GET'])
def home():
    return "OK", 200

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port, use_reloader=False)

if __name__ == "__main__":
    print("=== ЗАПУСК FLASK В ФОНЕ ===")
    flask_thread = threading.Thread(target=run_flask)
    flask_thread.daemon = True
    flask_thread.start()
    
    print("=== ЗАПУСК БОТА В ГЛАВНОМ ПОТОКЕ ===")
    try:
        asyncio.run(bot.main())
    except Exception as e:
        print(f"!!! ОШИБКА В БОТЕ: {e} !!!")
