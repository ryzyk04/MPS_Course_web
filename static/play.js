const form = document.querySelector('#prepare-form');
const settings = document.querySelector('#settings');
const statusBox = document.querySelector('#game-status');
const title = document.querySelector('#status-title');
const detail = document.querySelector('#status-detail');
const retry = document.querySelector('#check-status');
const resend = document.querySelector('#resend-settings');
let gameId = new URLSearchParams(location.search).get('game');
let pollTimer;
let waitingSince;

const difficultyMinutes = { easy: 8, medium: 6, hard: 4 };
document.querySelectorAll('input[name="level"]').forEach(option => {
  option.addEventListener('change', () => {
    document.querySelector('#minutes').value = difficultyMinutes[option.value];
    document.querySelector('#seconds').value = 0;
  });
});

async function request(path, body) {
  const response = await fetch(path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error('Сервер не смог обработать запрос. Попробуйте ещё раз.');
  return response.json();
}

function message(heading, text, state = '') {
  title.textContent = heading;
  detail.textContent = text;
  statusBox.className = state;
}

function showGame(game) {
  resend.hidden = game.status !== 'pending';
  gameId = game.id || game.game_id;
  settings.disabled = true;
  document.querySelector(`input[value="${game.level || 'easy'}"]`).checked = true;
  if (game.duration_seconds) {
    document.querySelector('#minutes').value = Math.floor(game.duration_seconds / 60);
    document.querySelector('#seconds').value = game.duration_seconds % 60;
  }
  document.querySelectorAll('.steps li').forEach(item => item.removeAttribute('aria-current'));
  document.querySelector(game.status === 'ready' ? '#step-ready' : '#step-setup').setAttribute('aria-current', 'step');
  if (['started', 'won', 'lost'].includes(game.status)) {
    message('Игра началась', 'Открываем руководство…', 'ready');
    window.location.replace('/guide?game=' + encodeURIComponent(gameId));
    return false;
  }
  if (game.status === 'superseded') {
    message('Настройки заменены', 'В другой вкладке подготовлена новая игра. Обновите страницу.', 'error');
    return false;
  }
  if (game.status === 'ready') {
    if (!document.querySelector('#guide-prefetch')) {
      const link = document.createElement('link');
      link.id = 'guide-prefetch';
      link.rel = 'prefetch';
      link.href = '/guide?game=' + encodeURIComponent(gameId);
      document.head.append(link);
    }
    message('Нажмите кнопку на бомбе', 'Устройство получило все настройки. После нажатия кнопки игра начнётся, а здесь откроется руководство.', 'ready');
  } else {
    message('Ждём подтверждения устройства', 'Настройки сохранены на сервере. Ожидаем, когда ESP получит и применит их.');
  }
  return true;
}

async function poll() {
  clearTimeout(pollTimer);
  try {
    const game = await request(`/api/game/${encodeURIComponent(gameId)}`);
    if (!showGame(game)) return;
    retry.hidden = true;
    if (game.status === 'pending' && Date.now() - waitingSince > 20000) {
      message('Устройство пока не подтвердило настройки', 'Проверьте питание и Wi-Fi устройства. Страница продолжает ждать ответ.', 'error');
      pollTimer = setTimeout(poll, 3000);
      return;
    }
    pollTimer = setTimeout(poll, game.status === 'ready' ? 300 : 1200);
  } catch {
    message('Нет связи с сервером', 'Проверьте подключение и повторите проверку. Сохранённые настройки не меняются.', 'error');
    pollTimer = setTimeout(poll, 3000);
  }
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  const duration = Number(document.querySelector('#minutes').value) * 60 + Number(document.querySelector('#seconds').value);
  if (!Number.isInteger(duration) || duration < 1 || duration > 86400) {
    message('Проверьте время', 'Укажите время от 1 секунды до 24 часов.', 'error');
    return;
  }
  settings.disabled = true;
  message('Отправляем настройки', 'Готовим новую игру…');
  try {
    const game = await request('/api/game/prepare', {
      level: form.elements.level.value, duration_seconds: duration,
    });
    history.replaceState(null, '', '/play?game=' + encodeURIComponent(game.game_id));
    waitingSince = Date.now();
    showGame(game);
    resume();
  } catch (error) {
    // A lost response may follow a committed request. Recover before offering a new submission.
    message('Не удалось подтвердить отправку', 'Вернитесь к настройке и повторите подготовку игры.', 'error');
    retry.textContent = 'Вернуться к настройке';
    retry.hidden = false;
  }
});

function resume() {
  clearTimeout(pollTimer);
  retry.hidden = true;
  settings.disabled = Boolean(gameId);
  document.querySelector('#new-game').hidden = !gameId;
  if (gameId) {
    waitingSince = Date.now();
    poll();
  }
}
retry.addEventListener('click', () => {
  if (gameId) resume();
  else window.location.replace('/play');
});
resend.addEventListener('click', async () => {
  clearTimeout(pollTimer);
  resend.disabled = true;
  try {
    await request(`/api/game/${encodeURIComponent(gameId)}/resend`, {});
    waitingSince = Date.now();
    retry.hidden = true;
    await poll();
  } catch {
    message('Не удалось повторить отправку', 'Проверьте соединение и актуальный статус игры.', 'error');
    retry.hidden = false;
  } finally {
    resend.disabled = false;
  }
});
window.addEventListener('pagehide', () => clearTimeout(pollTimer));
window.addEventListener('pageshow', event => { if (event.persisted) resume(); });
resume();
