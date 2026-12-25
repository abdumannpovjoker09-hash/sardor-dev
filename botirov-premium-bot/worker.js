const esc = s => String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const btn = (text, data) => ({ text: text, callback_data: data });
const kb = rows => ({ reply_markup: { inline_keyboard: rows } });
const back = [btn('🔄 Asosiy menyu','menu')];

async function hash(s) {
  const b = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
  return Array.from(new Uint8Array(b)).map(x => x.toString(16).padStart(2,'0')).join('');
}
async function tg(env, method, body) {
  const r = await fetch('https://api.telegram.org/bot' + env.BOT_TOKEN + '/' + method, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  return r.json();
}
const send = (env, id, text, extra) => tg(env, 'sendMessage', Object.assign({ chat_id: id, text: text, parse_mode: 'HTML' }, extra || {}));
const q = (env, sql, ...a) => env.DB.prepare(sql).bind(...a);
const getUser = (env, id) => q(env, 'SELECT * FROM users WHERE id=?', id).first();
async function setting(env, k) { const r = await q(env, 'SELECT v FROM settings WHERE k=?', k).first(); return r ? r.v : ''; }
const channels = async env => (await q(env, 'SELECT * FROM channels').all()).results;
const adminId = async env => Number(await setting(env, 'admin_id')) || 0;

async function missing(env, uid) {
  const out = [];
  for (const c of await channels(env)) {
    const r = await tg(env, 'getChatMember', { chat_id: c.chat_id, user_id: uid });
    if (!r.ok) continue;
    const s = r.result.status;
    if (s === 'left' || s === 'kicked' || (s === 'restricted' && !r.result.is_member)) out.push(c);
  }
  return out;
}
function joinKeys(list) {
  const rows = list.map((c, i) => [{ text: '➕ ' + (c.title || 'Kanal ' + (i + 1)), url: c.link, style: 'primary' }]);
  rows.push([Object.assign(btn('✅ Tekshirish','check'), { style: 'success' })]);
  return kb(rows);
}
async function menu(env, id) {
  const old = await q(env, 'SELECT last_menu FROM users WHERE id=?', id).first();
  if (old && old.last_menu) await tg(env, 'deleteMessage', { chat_id: id, message_id: old.last_menu });
  const sent = await send(env, id, '🌟 <b>𝗕𝗢𝗧𝗜𝗥𝗢𝗩 𝗣𝗥𝗘𝗠𝗜𝗨𝗠</b> 🌟\n\n👋 <b>Xush kelibsiz, aziz do\'stim!</b>\n\n🤝 Do\'stlaringizni taklif qiling\n🎡 Har kuni omadingizni sinang\n🎁 Ball yig\'ib, <b>Telegram Premium</b> oling!\n\n🚀 <i>Har bir do\'st sizni maqsadga yaqinlashtiradi!</i>\n\n👇 <b>Kerakli bo\'limni tanlang:</b>', kb([
  [Object.assign(btn('🏆 TOP foydalanuvchilar','top'), { style: 'primary' })],
  [Object.assign(btn('⭐️ Premium olish','premium'), { style: 'success' })],
  [Object.assign(btn('🤝 Do\'st taklif qilish','invite'), { style: 'primary' }), Object.assign(btn('🎡 Baraban','spin'), { style: 'danger' })],
  [Object.assign(btn('👤 Mening hisobim','me'), { style: 'success' })],
  [btn('📖 Qo\'llanma','help'), btn('💬 Administrator','adm_info')]
]));
  if (sent.ok) await q(env, 'UPDATE users SET last_menu=? WHERE id=?', sent.result.message_id, id).run();
}

async function celebrate(env, uid) {
  const limit = Number(await setting(env, 'limit'));
  await q(env, 'UPDATE users SET notified=0 WHERE id=? AND balance<?', uid, limit).run();
  const r = await q(env, 'UPDATE users SET notified=1 WHERE id=? AND notified=0 AND is_out=0 AND balance>=?', uid, limit).run();
  if (!r.meta.changes) return;
  const u = await getUser(env, uid);
  await send(env, uid, '🎉🎊 <b>𝗧𝗔𝗕𝗥𝗜𝗞𝗟𝗔𝗬𝗠𝗜𝗭, ' + esc(u.name) + '!</b> 🎊🎉\n\n🏆 <b>Siz ' + limit + ' ball yig\'dingiz!</b>\n\n👏 Bu ajoyib natija. Sabringiz, harakatingiz va do\'stlaringizni taklif qilganingiz uchun <b>katta rahmat!</b> 🙏💙\n\n🎁 Endi siz <b>1 oylik Telegram Premium</b> olishingiz mumkin ⭐️\n\n👇 Quyidagi tugmani bosing, so\'rovingiz adminga yuboriladi.', kb([[Object.assign(btn('📨 Adminga xabar yuborish','premium'), { style: 'success' })]]));
}

async function restore(env, u) {
  const r = await q(env, 'UPDATE users SET is_out=0, balance=balance+penalty WHERE id=? AND is_out=1', u.id).run();
  if (!r.meta.changes) return;
  if (u.penalty) await q(env, 'UPDATE users SET penalty=0 WHERE id=?', u.id).run();
  await send(env, u.id, '✅ Qaytganingiz uchun rahmat! Ayirilgan ball qaytarildi.');
  await celebrate(env, u.id);
  if (u.ref_state === 2) {
    const x = await q(env, 'UPDATE users SET ref_state=1 WHERE id=? AND ref_state=2', u.id).run();
    if (x.meta.changes) {
      await q(env, 'UPDATE users SET balance=balance+? WHERE id=?', u.ref_amount, u.ref_by).run();
      await send(env, u.ref_by, '✅ Do\'stingiz ' + esc(u.name) + ' qaytdi, ' + u.ref_amount + ' ball qaytarildi.');
      await celebrate(env, u.ref_by);
    }
  }
}
async function leave(env, u) {
  const fine = Math.max(0, Math.min(u.balance, Number(await setting(env, 'jarima'))));
  const r = await q(env, 'UPDATE users SET is_out=1, penalty=?, balance=balance-? WHERE id=? AND is_out=0', fine, fine, u.id).run();
  if (!r.meta.changes) return;
  await send(env, u.id, '⚠️ Siz kanaldan chiqdingiz' + (fine ? ' va ' + fine + ' ball ayirildi' : '') + '. Qayta obuna bo\'ling 👇', joinKeys(await missing(env, u.id)));
  const x = await q(env, 'UPDATE users SET ref_state=2 WHERE id=? AND ref_state=1', u.id).run();
  if (x.meta.changes) {
    await q(env, 'UPDATE users SET balance=balance-? WHERE id=?', u.ref_amount, u.ref_by).run();
    await send(env, u.ref_by, 'ℹ️ Do\'stingiz ' + esc(u.name) + ' kanaldan chiqdi, ' + u.ref_amount + ' ball ayirildi. U qaytsa, ball ham qaytadi.');
  }
}

async function gate(env, id) {
  let u = await getUser(env, id);
  if (!u.agreed) {
    await send(env, id, '👋 <b>𝗔𝗦𝗦𝗔𝗟𝗢𝗠𝗨 𝗔𝗟𝗔𝗬𝗞𝗨𝗠, ' + esc(u.name) + '!</b>\n\n✨ <b>Botirov Premium</b> botiga xush kelibsiz! Sizni ko\'rib turganimizdan xursandmiz 😊\n\n🎁 Bu yerda do\'stlaringizni taklif qilib, ball yig\'asiz va <b>Telegram Premium</b> sovg\'asiga ega bo\'lasiz.\n\n📌 Davom etishdan avval qoidalar bilan tanishib chiqing:\n\n📜 <b>𝗤𝗢𝗜𝗗𝗔𝗟𝗔𝗥</b>\n\n1️⃣ <b>Halollik.</b> Soxta akkaunt ochish va aldash taqiqlanadi, bunday ballar bekor qilinadi.\n\n2️⃣ <b>Obuna.</b> Kanaldan chiqsangiz, ball ayiriladi.\n\n3️⃣ <b>Ballar.</b> 🎁 Ballaringizni yig\'ing va <b>Telegram Premium</b>ga almashtiring! ⭐️\n\n4️⃣ <b>Telefon raqam.</b> Faqat soxta hisoblardan himoya uchun saqlanadi.\n\n5️⃣ <b>Xavfsizlik.</b> Kod, parol va karta ma\'lumotini hech kimga bermang.\n\n🤝 Rozi bo\'lsangiz, quyidagi tugmani bosing 👇', kb([[Object.assign(btn('✅ O\'qidim va roziman','agree'), { style: 'success' })]]));
    return false;
  }
  const m = await missing(env, id);
  if (m.length) {
    await send(env, id, '🎁 Davom etish uchun kanallarimizga obuna bo\'ling va <b>Tekshirish</b> tugmasini bosing 👇', joinKeys(m));
    return false;
  }
  if (!u.phone) {
    await send(env, id, '📱 Soxta hisoblardan himoyalanish uchun telefon raqamingizni yuboring 👇', { reply_markup: { keyboard: [[{ text: '📞 Telefon raqamni yuborish', request_contact: true }]], resize_keyboard: true, one_time_keyboard: true } });
    return false;
  }
  if (u.is_out) await restore(env, u);
  if (u.ref_by && u.ref_state === 0) {
    const bonus = Number(await setting(env, 'referal'));
    const r = await q(env, 'UPDATE users SET ref_state=1, ref_amount=? WHERE id=? AND ref_state=0', bonus, id).run();
    if (r.meta.changes) {
      await q(env, 'UPDATE users SET balance=balance+? WHERE id=?', bonus, u.ref_by).run();
      await send(env, u.ref_by, '🎉 Do\'stingiz ' + esc(u.name) + ' qo\'shildi! Sizga ' + bonus + ' ball berildi.');
      await celebrate(env, u.ref_by);
    }
  }
  return true;
}

const panel = (env, id) => send(env, id, '🛠 <b>𝗔𝗗𝗠𝗜𝗡 𝗣𝗔𝗡𝗘𝗟</b>\n\n📈 <b>Statistika</b>\nFoydalanuvchilar soni\n\n📥 <b>So\'rovlar</b>\nPremium so\'raganlar\n\n📢 <b>Kanallar</b>\nQo\'shish va o\'chirish\n\n🤝 <b>Do\'st balli</b>\nBitta do\'st uchun ball\n\n🏆 <b>Premium limiti</b>\nPremium uchun kerakli ball\n\n⚠️ <b>Jarima</b>\nKanaldan chiqqanga ayiriladigan ball\n\n🎡 <b>Baraban</b>\nTushadigan ballar\n\n👇 Kerakli bo\'limni tanlang:', kb([
  [btn('📈 Statistika','a:stat'), btn('📥 So\'rovlar','a:req')],
  [btn('📢 Kanallar','a:ch'), btn('➕ Kanal qo\'shish','a:set:kanal')],
  [btn('🤝 Do\'st balli','a:set:referal'), btn('🏆 Premium limiti','a:set:limit')],
  [btn('⚠️ Jarima','a:set:jarima'), btn('🎡 Baraban','a:set:baraban')]
]));
const adminBack = kb([[btn('🛠 Admin panel','a:panel')]]);

async function adminInput(env, id, key, text) {
  if (key === 'kanal') {
    const chat = await tg(env, 'getChat', { chat_id: text });
    if (!chat.ok) return send(env, id, '❌ <b>Kanal topilmadi</b>\n\n✏️ @username yoki -100... ID yuboring.\n\n↩️ Bekor qilish: /admin');
    const me = await tg(env, 'getMe', {});
    const m = await tg(env, 'getChatMember', { chat_id: chat.result.id, user_id: me.result.id });
    if (!m.ok || m.result.status !== 'administrator') return send(env, id, '❌ <b>Bot admin emas</b>\n\n1️⃣ Botni kanalga admin qiling.\n\n2️⃣ Kanalni qayta yuboring.');
    let link = chat.result.username ? 'https://t.me/' + chat.result.username : '';
    if (!link) { const l = await tg(env, 'createChatInviteLink', { chat_id: chat.result.id }); if (!l.ok) return send(env, id, '❌ <b>Huquq yetmayapti</b>\n\nBotga taklif havolasi yaratish huquqini bering.'); link = l.result.invite_link; }
    await q(env, 'INSERT OR REPLACE INTO channels VALUES(?,?,?)', String(chat.result.id), chat.result.title, link).run();
  } else {
    const v = text.replace(/\s/g, '');
    const ok = key === 'baraban' ? /^\d{1,6}(,\d{1,6}){1,11}$/.test(v) : /^\d{1,7}$/.test(v) && (key === 'jarima' || Number(v) > 0);
    if (!ok) return send(env, id, '❌ <b>Noto\'g\'ri qiymat</b>\n\n✏️ Qayta yuboring.\n\n↩️ Bekor qilish: /admin');
    await q(env, 'UPDATE settings SET v=? WHERE k=?', v, key).run();
  }
  await q(env, "UPDATE users SET state='' WHERE id=?", id).run();
  await send(env, id, '✅ <b>Saqlandi!</b>');
  return panel(env, id);
}

async function adminAction(env, id, p) {
  if (p[1] === 'panel') { await q(env, "UPDATE users SET state='' WHERE id=?", id).run(); return panel(env, id); }
  if (p[1] === 'stat') {
    const s = await q(env, 'SELECT COUNT(*) a, COUNT(phone) b FROM users').first();
    const w = await q(env, "SELECT COUNT(*) c FROM requests WHERE status='new'").first();
    const ch = await channels(env);
    return send(env, id, '📈 <b>𝗦𝗧𝗔𝗧𝗜𝗦𝗧𝗜𝗞𝗔</b>\n\n👥 <b>Jami:</b> ' + s.a + '\n\n✅ <b>Ro\'yxatdan o\'tgan:</b> ' + s.b + '\n\n📥 <b>Yangi so\'rovlar:</b> ' + w.c + '\n\n📢 <b>Kanallar:</b> ' + ch.length, adminBack);
  }
  if (p[1] === 'set') {
    const k = p[2];
    await q(env, 'UPDATE users SET state=? WHERE id=?', k, id).run();
    if (k === 'kanal') return send(env, id, '➕ <b>𝗞𝗔𝗡𝗔𝗟 𝗤𝗢\'𝗦𝗛𝗜𝗦𝗛</b>\n\n1️⃣ Botni kanalga admin qiling.\n\n2️⃣ Kanal @username yoki -100... ID yuboring.', adminBack);
    const titles = { referal: '🤝 Do\'st balli', limit: '🏆 Premium limiti', jarima: '⚠️ Jarima', baraban: '🎡 Baraban' };
    const hint = k === 'baraban' ? '✏️ Ballarni vergul bilan yuboring.\n\n📌 Misol: 10,20,50,100' : '✏️ Yangi sonni yuboring.';
    return send(env, id, '<b>' + titles[k] + '</b>\n\n📊 <b>Hozir:</b> ' + await setting(env, k) + '\n\n' + hint, adminBack);
  }
  if (p[1] === 'ch') {
    const list = await channels(env);
    if (!list.length) return send(env, id, '📢 <b>𝗞𝗔𝗡𝗔𝗟𝗟𝗔𝗥</b>\n\n📭 Hozircha kanal yo\'q.\n\n➕ Admin paneldan qo\'shing.', adminBack);
    const t = list.map((c, i) => (i + 1) + '. <b>' + esc(c.title) + '</b>\n🔗 ' + esc(c.link)).join('\n\n');
    return send(env, id, '📢 <b>𝗞𝗔𝗡𝗔𝗟𝗟𝗔𝗥</b>\n\n' + t + '\n\n🗑 O\'chirish uchun tugmani bosing:', kb(list.map(c => [btn('🗑 ' + c.title, 'a:del:' + c.chat_id)]).concat([[btn('🛠 Admin panel','a:panel')]])));
  }
  if (p[1] === 'del') { await q(env, 'DELETE FROM channels WHERE chat_id=?', p[2]).run(); return send(env, id, '✅ <b>Kanal o\'chirildi.</b>', adminBack); }
  if (p[1] === 'req') {
    const list = (await q(env, "SELECT * FROM requests WHERE status='new' LIMIT 10").all()).results;
    if (!list.length) return send(env, id, '📥 <b>𝗦𝗢\'𝗥𝗢𝗩𝗟𝗔𝗥</b>\n\n📭 Yangi so\'rov yo\'q.', adminBack);
    for (const r of list) await showRequest(env, id, r);
    return;
  }
  if (p[1] === 'ok' || p[1] === 'no') {
    const r = await q(env, 'SELECT * FROM requests WHERE id=?', p[2]).first();
    const x = await q(env, "UPDATE requests SET status=? WHERE id=? AND status='new'", p[1], p[2]).run();
    if (!r || !x.meta.changes) return send(env, id, 'ℹ️ Bu so\'rov allaqachon ko\'rilgan.', adminBack);
    if (p[1] === 'no') await q(env, 'UPDATE users SET balance=balance+? WHERE id=?', r.amount, r.user_id).run();
    await send(env, r.user_id, p[1] === 'ok' ? '🎉 <b>Tabriklaymiz!</b>\n\n⭐️ Premium sovg\'a qilindi.' : '🙏 <b>So\'rovingiz rad etildi.</b>\n\n💰 Ballaringiz qaytarildi.');
    return send(env, id, '✅ <b>Bajarildi.</b>', adminBack);
  }
}
async function showRequest(env, admin, r) {
  const u = await getUser(env, r.user_id);
  const n = await q(env, 'SELECT COUNT(*) c FROM users WHERE ref_by=? AND ref_state=1', r.user_id).first();
  return send(env, admin, '📥 <b>So\'rov #' + r.id + '</b>\n\n👤 <a href="tg://user?id=' + r.user_id + '">' + esc(u.name) + '</a>\n\n🆔 <b>ID:</b> <code>' + r.user_id + '</code>\n\n👥 <b>Faol do\'stlar:</b> ' + n.c + '\n\n💰 <b>Ball:</b> ' + r.amount + (u.is_out ? '\n\n⚠️ Hozir kanaldan chiqqan' : ''), kb([[Object.assign(btn('✅ Berildi','a:ok:' + r.id), { style: 'success' }), Object.assign(btn('❌ Rad etish','a:no:' + r.id), { style: 'danger' })]]));
}

async function action(env, id, data) {
  if (data === 'agree') { await q(env, 'UPDATE users SET agreed=1 WHERE id=?', id).run(); data = 'check'; }
  if (!(await gate(env, id))) return;
  const u = await getUser(env, id);
  const limit = Number(await setting(env, 'limit'));
  if (data === 'check' || data === 'menu') return menu(env, id);
  if (data === 'invite' || data === 'premium' && u.balance < limit) {
    const me = await tg(env, 'getMe', {});
    const link = 'https://t.me/' + me.result.username + '?start=' + id;
    const bonus = Number(await setting(env, 'referal'));
    const left = Math.max(0, limit - u.balance);
    const head = data === 'premium'
      ? '⭐️ <b>𝗣𝗥𝗘𝗠𝗜𝗨𝗠 𝗢𝗟𝗜𝗦𝗛</b>\n\n🏆 <b>Kerak:</b> ' + limit + ' ball\n💰 <b>Sizda:</b> ' + u.balance + ' ball\n🎯 <b>Yetmayapti:</b> ' + left + ' ball\n\n👥 Taxminan <b>' + Math.ceil(left / bonus) + '</b> ta do\'st taklif qilsangiz yetadi!'
      : '🤝 <b>𝗗𝗢\'𝗦𝗧 𝗧𝗔𝗞𝗟𝗜𝗙 𝗤𝗜𝗟𝗜𝗦𝗛</b>\n\n🎁 <b>Har bir do\'st uchun:</b> ' + bonus + ' ball\n\n✅ Do\'stingiz havola orqali kiradi\n✅ Kanallarga obuna bo\'ladi\n✅ Sizga ball qo\'shiladi';
    return send(env, id, head + '\n\n🔗 <b>Sizning havolangiz:</b>\n' + link, kb([[{ text: '📨 Do\'stlarga ulashish', url: 'https://t.me/share/url?url=' + encodeURIComponent(link), style: 'success' }], back]));
  }
  if (data === 'me') {
    const n = await q(env, 'SELECT COUNT(*) c FROM users WHERE ref_by=? AND ref_state=1', id).first();
    return send(env, id, '👤 <b>𝗠𝗘𝗡𝗜𝗡𝗚 𝗛𝗜𝗦𝗢𝗕𝗜𝗠</b>\n\n🆔 <b>ID:</b> <code>' + id + '</code>\n\n💰 <b>Ballar:</b> ' + u.balance + '\n\n👥 <b>Faol do\'stlar:</b> ' + n.c + '\n\n🎯 <b>Premiumgacha:</b> ' + Math.max(0, limit - u.balance) + ' ball', kb([back]));
  }
  if (data === 'spin') {
    const day = new Date(Date.now() + 5 * 3600000).toISOString().slice(0, 10);
    const r = await q(env, 'UPDATE users SET last_spin=? WHERE id=? AND last_spin<>?', day, id, day).run();
    if (!r.meta.changes) return send(env, id, '🎡 <b>𝗕𝗔𝗥𝗔𝗕𝗔𝗡</b>\n\n⏳ <b>Bugun aylantirib bo\'ldingiz.</b>\n\n🌙 Ertaga yana keling, sizni kutamiz!', kb([back]));
    const vals = (await setting(env, 'baraban')).split(',').map(Number);
    const win = vals[crypto.getRandomValues(new Uint32Array(1))[0] % vals.length];
    await q(env, 'UPDATE users SET balance=balance+? WHERE id=?', win, id).run();
    await send(env, id, '🎡 <b>𝗕𝗔𝗥𝗔𝗕𝗔𝗡</b>\n\n🎉 <b>Tabriklaymiz!</b>\n\n💰 <b>Yutuq:</b> +' + win + ' ball\n⭐️ <b>Jami:</b> ' + (u.balance + win) + ' ball\n\n🗓 Keyingi aylantirish: ertaga', kb([back]));
    return celebrate(env, id);
  }
  if (data === 'top') {
    const list = (await q(env, 'SELECT id,name,balance FROM users WHERE phone IS NOT NULL ORDER BY balance DESC LIMIT 10').all()).results;
    const medals = ['🥇','🥈','🥉'];
    const t = list.map((x, i) => (medals[i] || (i + 1) + '.') + ' ' + esc(x.name) + ' (' + String(x.id).slice(0, 2) + '***' + String(x.id).slice(-3) + ') — <b>' + x.balance + '</b> ball').join('\n\n');
    return send(env, id, '📊 <b>𝗘𝗡𝗚 𝗙𝗔𝗢𝗟 𝗜𝗦𝗛𝗧𝗜𝗥𝗢𝗞𝗖𝗛𝗜𝗟𝗔𝗥</b>\n\n' + t, kb([back]));
  }
  if (data === 'help') return send(env, id, '📖 <b>𝗤𝗢\'𝗟𝗟𝗔𝗡𝗠𝗔</b>\n\n1️⃣ <b>Obuna bo\'ling</b>\nBarcha kanallarga a\'zo bo\'ling.\n\n2️⃣ <b>Do\'st taklif qiling</b>\nShaxsiy havolangizni yuboring. Har bir do\'st uchun ' + await setting(env, 'referal') + ' ball.\n\n3️⃣ <b>Barabanni aylantiring</b>\nKuniga 1 marta, mutlaqo bepul.\n\n4️⃣ <b>Premium oling</b>\n' + limit + ' ball yig\'ib, <b>Premium olish</b> tugmasini bosing. Administrator tekshirib, sovg\'a qiladi.\n\n⚠️ <b>Eslatma</b>\nSiz yoki do\'stingiz kanaldan chiqsa, ball ayiriladi.\n\n🎁 <b>Ballar faqat Telegram Premium\'ga almashtiriladi.</b> ⭐️', kb([back]));
  if (data === 'adm_info') return send(env, id, '💬 <b>𝗔𝗗𝗠𝗜𝗡𝗜𝗦𝗧𝗥𝗔𝗧𝗢𝗥</b>\n\n👋 Salomlashing va ID raqamingizni yuboring.\n\n✍️ Savolni bitta xabarda, aniq yozing.\n\n⏳ Javobni sabr bilan kuting.\n\n🤝 Hurmat bilan muomala qiling.\n\n🔒 <b>Diqqat!</b> Admin kod, parol, karta yoki pul so\'ramaydi. So\'rasa, bu firibgar!', kb([[{ text: '✍️ Adminga yozish', url: 'https://t.me/' + env.ADMIN_USERNAME }], back]));
  if (data === 'premium') {
    const open = await q(env, "SELECT id FROM requests WHERE user_id=? AND status='new'", id).first();
    if (open) return send(env, id, '⏳ So\'rovingiz ko\'rib chiqilmoqda.', kb([back]));
    const d = await q(env, 'UPDATE users SET balance=balance-? WHERE id=? AND balance>=?', limit, id, limit).run();
    if (!d.meta.changes) return;
    const ins = await q(env, 'INSERT OR IGNORE INTO requests(user_id,amount) VALUES(?,?)', id, limit).run();
    if (!ins.meta.changes) return q(env, 'UPDATE users SET balance=balance+? WHERE id=?', limit, id).run();
    const admin = await adminId(env);
    if (admin) await showRequest(env, admin, { id: ins.meta.last_row_id, user_id: id, amount: limit });
    await q(env, 'UPDATE users SET notified=0 WHERE id=?', id).run();
    return send(env, id, '💙 <b>𝗞𝗔𝗧𝗧𝗔 𝗥𝗔𝗛𝗠𝗔𝗧!</b> 💙\n\n✅ So\'rovingiz qabul qilindi.\n\n👨‍💼 <b>Adminimiz siz bilan bog\'lanadi</b>, hisobingizni tekshirib, <b>1 oylik Telegram Premium</b> sovg\'a qiladi 🎁⭐️\n\n🤗 Bizga ishonch bildirganingiz uchun tashakkur!\n\n🚀 <b>To\'xtab qolmang!</b> Do\'stlaringizni yana taklif qiling, ball yig\'ing va keyingi Premium\'ni ham qo\'lga kiriting 🔥', kb([[Object.assign(btn('🤝 Yana do\'st taklif qilish','invite'), { style: 'primary' })], back]));
  }
}

async function handle(env, up) {
  if (up.chat_member) {
    const c = up.chat_member;
    if (!(await q(env, 'SELECT 1 FROM channels WHERE chat_id=?', String(c.chat.id)).first())) return;
    const u = await getUser(env, c.new_chat_member.user.id);
    if (!u || !u.phone) return;
    const s = c.new_chat_member.status;
    if (s === 'left' || s === 'kicked') return leave(env, u);
    if (u.is_out && !(await missing(env, u.id)).length) return restore(env, u);
    return;
  }
  if (up.callback_query) {
    const c = up.callback_query;
    await tg(env, 'answerCallbackQuery', { callback_query_id: c.id });
    const id = c.from.id;
    if (!(await getUser(env, id))) return send(env, id, '/start bosing.');
    if (c.data.startsWith('a:')) { if (id === await adminId(env)) await adminAction(env, id, c.data.split(':')); }
    else await action(env, id, c.data);
    if (c.message) await tg(env, 'deleteMessage', { chat_id: c.message.chat.id, message_id: c.message.message_id });
    return;
  }
  const m = up.message;
  if (!m || m.chat.type !== 'private') return;
  const id = m.from.id;
  const text = m.text || '';
  let ref = null;
  const match = text.match(/^\/start (\d{1,15})$/);
  if (match && Number(match[1]) !== id && await getUser(env, Number(match[1]))) ref = Number(match[1]);
  await q(env, 'INSERT OR IGNORE INTO users(id,name,ref_by) VALUES(?,?,?)', id, m.from.first_name, ref).run();
  if (m.from.username && m.from.username.toLowerCase() === env.ADMIN_USERNAME.toLowerCase()) {
    await q(env, "INSERT OR IGNORE INTO settings VALUES('admin_id',?)", String(id)).run();
  }
  const isAdmin = id === await adminId(env);
  if (isAdmin && text === '/admin') { await q(env, "UPDATE users SET state='' WHERE id=?", id).run(); return panel(env, id); }
  const u = await getUser(env, id);
  if (isAdmin && u.state && text && !text.startsWith('/')) return adminInput(env, id, u.state, text.trim());
  if (m.contact) {
    const phone = String(m.contact.phone_number).replace(/\D/g, '');
    if (m.contact.user_id !== id || !phone.startsWith('998')) return send(env, id, '❌ Faqat o\'zingizning +998 raqamingizni tugma orqali yuboring.');
    const r = await q(env, 'UPDATE OR IGNORE users SET phone=? WHERE id=?', phone, id).run();
    if (!r.meta.changes) return send(env, id, '❌ Bu raqam boshqa hisobda ishlatilgan.');
    await send(env, id, '✅ Raqamingiz qabul qilindi!', { reply_markup: { remove_keyboard: true } });
  }
  if (text.startsWith('/start')) await tg(env, 'deleteMessage', { chat_id: id, message_id: m.message_id });
  if (await gate(env, id)) return menu(env, id);
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (!env.BOT_TOKEN) return new Response('BOT_TOKEN qo\'yilmagan');
    const secret = await hash(env.BOT_TOKEN);
    if (url.pathname === '/setup') {
      const r = await tg(env, 'setWebhook', { url: url.origin + '/webhook', secret_token: secret, allowed_updates: ['message','callback_query','chat_member'] });
      return new Response(r.ok ? 'Bot ulandi ✅' : 'Xato: ' + r.description, { headers: { 'content-type': 'text/plain; charset=utf-8' } });
    }
    if (url.pathname === '/webhook' && req.method === 'POST' && req.headers.get('x-telegram-bot-api-secret-token') === secret) {
      try { await handle(env, await req.json()); } catch (e) { console.log(e.stack || String(e)); }
      return new Response('ok');
    }
    return new Response('Botirov Premium');
  }
};
