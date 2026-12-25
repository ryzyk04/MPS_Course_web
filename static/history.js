function duration(seconds) {
  return Math.floor(seconds / 60) + ' мин ' + (seconds % 60) + ' с';
}
async function loadHistory() {
  const status = document.querySelector('#history-status');
  try {
    const response = await fetch('/api/history', { cache: 'no-store' });
    if (!response.ok) throw new Error();
    const games = await response.json();
    const levels = { easy: 'Лёгкий', medium: 'Средний', hard: 'Сложный' };
    const puzzles = ['Провода', 'Саймон', 'Лабиринт'];
    for (const game of games) {
      const card = document.createElement('section');
      const heading = document.createElement('h2');
      const won = game.status === 'won';
      heading.textContent = won ? 'Победа' : 'Поражение';
      card.append(heading);
      const lines = [
        new Date(game.created_at * 1000).toLocaleString('ru-RU') + ' · ' + levels[game.level],
        'Время на игру — ' + duration(game.duration_seconds),
      ];
      if (won) lines.push('Время до победы — ' + (game.elapsed_ms == null ? 'нет данных' : duration(Math.floor(game.elapsed_ms / 1000))));
      for (const [i, name] of puzzles.entries()) {
        const result = game.solved_mask == null ? 'нет данных' :
          ((game.solved_mask & (1 << i)) ? 'решено' : 'не решено');
        lines.push(name + ' — ' + result);
      }
      for (const line of lines) {
        const p = document.createElement('p');
        p.textContent = line;
        card.append(p);
      }
      document.querySelector('#rounds').append(card);
    }
    status.textContent = games.length ? '' : 'Завершённых раундов пока нет.';
  } catch {
    status.textContent = 'Не удалось загрузить историю. Обновите страницу для повторной попытки.';
  }
}
loadHistory();
