const roundId = new URLSearchParams(location.search).get('game');
async function checkResult() {
  try {
    const response = await fetch('/api/game/' + encodeURIComponent(roundId), {
      cache: 'no-store', signal: AbortSignal.timeout(6000),
    });
    if (response.status === 404) return;
    if (response.ok) {
      const { status } = await response.json();
      if (status === 'lost') {
        const dialog = document.querySelector('#defeat-dialog');
        if (sessionStorage.getItem('dismissedDefeat') !== roundId) {
          dialog.addEventListener('close', () => sessionStorage.setItem('dismissedDefeat', roundId), { once: true });
          dialog.showModal();
        }
        return;
      }
      if (status === 'won') {
        const banner = document.querySelector('#round-result');
        banner.querySelector('h2').textContent = 'Победа! Все головоломки завершены.';
        banner.hidden = false;
        banner.scrollIntoView();
        return;
      }
      if (status === 'superseded') return;
    }
  } catch { /* Reconnect while the guide remains available. */ }
  setTimeout(checkResult, 1500);
}
if (roundId) checkResult();
