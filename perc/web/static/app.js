/* Запуск: Telegram SDK, сессия, вкладки, роутер. */
(async function () {
  'use strict';
  const P = window.PERC, TG = P.TG, { h } = P;
  if (TG) {
    try {
      TG.ready(); TG.expand();
      TG.setHeaderColor('#F4F0FF'); TG.setBackgroundColor('#F4F0FF');
      if (TG.disableVerticalSwipes) TG.disableVerticalSwipes();
      if (TG.BackButton) TG.BackButton.onClick(() => history.back());
    } catch (e) { /* старый клиент без части методов */ }
  }
  P.tabs = [
    { id: 'home', label: 'Главная', icon: 'home' },
    { id: 'play', label: 'Турниры', icon: 'trophy' },
    { id: 'teams', label: 'Команды', icon: 'team' },
    { id: 'casino', label: 'Казино', icon: 'casino' },
    { id: 'more', label: 'Ещё', icon: 'more' },
  ];
  if (!TG || !TG.initData) { P.gate('auth'); return; }
  try {
    P.S.session = await P.api('/api/session');
  } catch (e) {
    if (['subscribe', 'banned', 'auth'].includes(e.code)) return;
    P.mount(h('div', { class: 'stack' }, P.head('Не удалось войти'), h('div', { class: 'card stack' }, h('p', null, e.message), h('button', { class: 'btn', onclick: () => location.reload() }, 'Повторить'))));
    return;
  }
  if (!location.hash) location.hash = '#/home';
  P.render();
})();
