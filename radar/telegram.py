"""Envío de mensajes por Telegram. Reutilizable para cualquier otro aviso."""
import os
import requests


def enviar(texto: str) -> bool:
    token, chat = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram: faltan TELEGRAM_TOKEN o TELEGRAM_CHAT_ID; no se envía nada.")
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": texto[:4000], "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}},
            timeout=20)
    except requests.RequestException as e:
        # No se imprime el error completo: llevaría el token dentro de la dirección.
        print("Telegram: error de conexión", type(e).__name__)
        return False
    if not r.ok:
        print("Telegram: rechazado", r.status_code, r.json().get("description", ""))
    else:
        print("Telegram: enviado.")
    return r.ok


if __name__ == "__main__":
    import sys
    enviar(" ".join(sys.argv[1:]) or "Hola desde GitHub 👋")
