# Instagram bot

Telegram orqali boshqariladi. DM javob, izoh, rasm post va Reel.

## Reel
1. Botga video yuboring (yoki `/reel matn`, keyin video).
2. Video Catbox ga yuklanadi, ommaviy URL olinadi.
3. `/ha` — Instagram Reel qilib joylaydi. `/yoq` — bekor.

Telegram bot fayl limiti taxminan 20 MB. Video MP4 bo'lishi kerak.

## Muhit
Kalitlarni kodga yozmang. Render Environment:

- `COMPOSIO_API_KEY`, `COMPOSIO_USER_ID` — Composio loyihasidagi Instagram ulanishi
- `TELEGRAM_TOKEN`
- `ADMIN_USERNAME` — sukut bo'yicha `isamuv`
- `AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, `AI_IMAGE_MODEL` — post matni va rasm uchun
- `SYSTEM_PROMPT` — biznes haqida
- `CATBOX_USERHASH` — ixtiyoriy

Admin: Telegram foydalanuvchi nomi `@isamuv` yoki `ADMIN_CHAT_ID`.
