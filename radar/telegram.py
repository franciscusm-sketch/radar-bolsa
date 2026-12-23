"""Envío de mensajes por Telegram. Reutilizable para cualquier otro aviso."""
import os
import re
import requests


def enviar(texto: str) -> bool:
    token, chat = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    # Por si se ha pegado "Id: 123456789" en vez de solo el número.
    m = re.fullmatch(r"[^@\d-]*(-?\d{5,})\D*", chat)
    chat = m[1] if m else chat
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
        _diagnostico(token, chat)
    else:
        print("Telegram: enviado.")
    return r.ok


def _diagnostico(token, chat):
    """Pistas de por qué falla, sin escribir ningún identificador (el registro es público)."""
    try:
        d = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20).json()
    except (requests.RequestException, ValueError):
        return
    ids = {str((u.get("message") or {}).get("chat", {}).get("id")) for u in d.get("result", []) if u.get("message")}
    print("  Es solo un número:", chat.lstrip("-").isdigit())
    print("  Es el número del propio bot:", chat == token.split(":")[0])
    print("  Chats que han escrito al bot en 24 h:", len(ids), "| coincide con el guardado:", chat in ids)


if __name__ == "__main__":
    import sys
    enviar(" ".join(sys.argv[1:]) or "Hola desde GitHub 👋")
