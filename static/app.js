const $ = (selector) => document.querySelector(selector);
let busy = false;

async function api(path, method = 'GET', body) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = Array.isArray(data.detail)
      ? data.detail.map((item) => `${item.loc.join('.')}: ${item.msg}`).join('; ')
      : data.detail;
    throw new Error(detail || `Ошибка HTTP ${response.status}`);
  }
  return response.json();
}

function notice(message, error = false) {
  $('#notice').textContent = message;
  $('#notice').classList.toggle('error', error);
}

async function send(path, method, body, message) {
  if (busy) return;
  busy = true;
  document.querySelectorAll('button').forEach((button) => { button.disabled = true; });
  try {
    const result = await api(path, method, body);
    notice(`${message} Команда №${result.command_id} сохранена для ESP32.`);
  } catch (error) {
    notice(`Не удалось отправить команду: ${error.message}. Проверьте соединение перед повтором.`, true);
  } finally {
    busy = false;
    document.querySelectorAll('button').forEach((button) => { button.disabled = false; });
  }
}

$('#buzzer-form').addEventListener('submit', (event) => {
  event.preventDefault();
  send('/api/buzzer/play', 'POST', {
    duration_seconds: Number($('#buzzer-duration').value),
    frequency_hz: Number($('#buzzer-frequency').value),
  }, 'Запрошен сигнал.');
});
$('#timer-form').addEventListener('submit', (event) => {
  event.preventDefault();
  send('/api/timer', 'PUT', { duration_seconds: Number($('#timer-duration').value) }, 'Отправлена установка времени.');
});
$('#timer-start').addEventListener('click', () => send('/api/timer/start', 'POST', undefined, 'Запрошен запуск таймера.'));
$('#timer-stop').addEventListener('click', () => send('/api/timer/stop', 'POST', undefined, 'Запрошена остановка таймера.'));
$('#timer-minus').addEventListener('click', () => send('/api/timer/adjust', 'POST', { delta_seconds: -10 }, 'Запрошено уменьшение времени на 10 секунд.'));
$('#timer-plus').addEventListener('click', () => send('/api/timer/adjust', 'POST', { delta_seconds: 10 }, 'Запрошено увеличение времени на 10 секунд.'));
async function initialize() {
  try {
    const [presets, melodies, colors] = await Promise.all([
      api('/api/buzzer/presets'), api('/api/buzzer/melodies'), api('/api/colors'),
    ]);
    for (const preset of presets) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = preset.name;
      button.addEventListener('click', () => {
        $('#buzzer-duration').value = preset.duration_seconds;
        $('#buzzer-frequency').value = preset.frequency_hz;
      });
      $('#presets').append(button);
    }
    for (const melody of melodies) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'secondary';
      const name = document.createElement('span');
      name.textContent = melody.name;
      const notes = document.createElement('small');
      notes.textContent = `${melody.notes.map((note) => note.frequency_hz).join(' → ')} Гц`;
      button.append(name, notes);
      button.addEventListener('click', () => send(
        `/api/buzzer/melodies/${encodeURIComponent(melody.id)}/play`, 'POST', undefined,
        `Запрошена мелодия «${melody.name}».`,
      ));
      $('#melodies').append(button);
    }
    for (const color of colors) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'level';
      const dot = document.createElement('span');
      dot.className = 'dot swatch';
      dot.style.backgroundColor = `rgb(${color.rgb.join(',')})`;
      button.append(dot, document.createTextNode(color.label));
      button.addEventListener('click', () => send(
        '/api/color', 'PUT', { color: color.color }, `Отправлен цвет «${color.label}».`,
      ));
      $('#colors').append(button);
    }
    notice('Панель готова. Команды будут доступны ESP32 через API.');
  } catch (error) {
    notice(`Не удалось загрузить шаблоны: ${error.message}. Обновите страницу.`, true);
  }
}
async function checkConnection() {
  const label = $('#esp-link');
  try {
    const { connected } = await api('/api/esp32/connection');
    label.textContent = connected ? 'ESP подключена' : 'ESP вне сети. Команды ожидают подключения.';
  } catch {
    label.textContent = 'Нет связи с сервером';
  }
  setTimeout(checkConnection, 4000);
}
checkConnection();
initialize();
