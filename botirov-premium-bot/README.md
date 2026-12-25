# Botirov Premium bot

Telegram referal boti. JavaScript, Cloudflare Workers + D1.
Kutubxona kerak emas (Python emas, shuning uchun requirements.txt yo'q).

## Fayllar
- `worker.js` - botning butun kodi
- `schema.sql` - baza jadvallari
- `wrangler.toml` - Cloudflare sozlamalari
- `package.json` - deploy buyruqlari

## Funksiyalar
Qoidalarga rozilik, majburiy obuna, telefon raqam (+998), referal va ball,
kanaldan chiqsa ball ayirish, kunlik bepul baraban, TOP, Premium so'rovi,
admin panel (statistika, so'rovlar, kanallar, ball, limit, jarima, baraban).

## Joylash
1. `npm run deploy`
2. Cloudflare > Worker > Settings > Variables and Secrets: `BOT_TOKEN` (Secret).
3. Brauzerda `https://<worker-manzili>/setup` ni oching.

Yangi baza uchun: `wrangler.toml` da `database_id` ni almashtiring va `npm run db`.

Tokenni hech qachon repoga yozmang. Foydalanuvchilar ma'lumoti repoda yo'q.
