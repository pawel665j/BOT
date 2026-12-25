const mineflayer = require('mineflayer');
const axios = require('axios');

const bot = mineflayer.createBot({
    host: 'localhost',
    port: 25255,
    username: 'BotM',
    version: '1.21.4'
});

bot.on('spawn', () => console.log('[OK] BotM в игре.'));

bot.on('chat', async (username, message) => {
    if (username === 'BotM') return;

    // Реагируем только на имя или шепот
    if (!message.includes('BotM') && !message.startsWith('/w') && !message.startsWith('/tell')) return;

    // Чистим текст от имени бота
    const text = message.replace(/BotM/gi, '').replace(/^[,:.\s]+/, '').trim();
    if (!text) return;

    console.log(`[Запрос] ${username}: ${text}`);

    try {
        const res = await axios.post('http://127.0.0.1:1234/v1/chat/completions', {
            messages: [
                { role: "system", content: "Ты BotM. Отвечай кратко и по-человечески. Никаких координат." },
                { role: "user", content: text }
            ],
            temperature: 0.7,
            max_tokens: 50
        });

        bot.chat(res.data.choices[0].message.content);
    } catch (e) {
        console.log('[Ошибка] Модель молчит или недоступна.');
    }
});