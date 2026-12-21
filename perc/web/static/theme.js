/* Тема оформления: «авто» (как в Telegram/системе), «светлая», «тёмная».
   Подключается в <head> СИНХРОННО, до отрисовки, чтобы не было вспышки не той темы.
   Выбор хранится в localStorage (и, если доступно, в облаке Telegram — чтобы совпадал на всех устройствах). */
(function () {
  'use strict';
  var KEY = 'perc_theme', MODES = ['auto', 'light', 'dark'];
  var TG = window.Telegram && window.Telegram.WebApp;
  var COLORS = { light: '#F4F0FF', dark: '#120C24' };      // совпадают с --lav
  var mode = 'auto', listeners = [];

  function read() { try { var v = localStorage.getItem(KEY); return MODES.indexOf(v) >= 0 ? v : null; } catch (e) { return null; } }
  function write(v) { try { localStorage.setItem(KEY, v); } catch (e) { /* приватный режим */ } }

  function system() {
    try { if (TG && TG.colorScheme) return TG.colorScheme === 'dark' ? 'dark' : 'light'; } catch (e) { /* старый клиент */ }
    try { return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'; } catch (e) { return 'light'; }
  }
  function effective() { return mode === 'auto' ? system() : mode; }

  function apply() {
    var t = effective(), root = document.documentElement;
    root.setAttribute('data-theme', t);
    var m = document.querySelector('meta[name="theme-color"]'); if (m) m.setAttribute('content', COLORS[t]);
    var cs = document.querySelector('meta[name="color-scheme"]'); if (cs) cs.setAttribute('content', t);
    try { if (TG) { TG.setHeaderColor(COLORS[t]); TG.setBackgroundColor(COLORS[t]); if (TG.setBottomBarColor) TG.setBottomBarColor(COLORS[t]); } } catch (e) { /* нет метода */ }
    listeners.forEach(function (fn) { try { fn(t, mode); } catch (e) { /* ignore */ } });
  }

  function set(v) {
    if (MODES.indexOf(v) < 0) return;
    mode = v; write(v);
    try { if (TG && TG.CloudStorage && TG.CloudStorage.setItem) TG.CloudStorage.setItem(KEY, v); } catch (e) { /* ignore */ }
    apply();
  }

  mode = read() || 'auto';
  apply();

  // Авто-режим следует за темой Telegram и системы.
  try { if (TG && TG.onEvent) TG.onEvent('themeChanged', function () { if (mode === 'auto') apply(); }); } catch (e) { /* ignore */ }
  try {
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    var onChange = function () { if (mode === 'auto') apply(); };
    mq.addEventListener ? mq.addEventListener('change', onChange) : mq.addListener && mq.addListener(onChange);
  } catch (e) { /* ignore */ }

  // Первый вход на новом устройстве: подтягиваем выбор из облака Telegram.
  if (!read()) {
    try {
      if (TG && TG.CloudStorage && TG.CloudStorage.getItem) TG.CloudStorage.getItem(KEY, function (err, v) {
        if (!err && MODES.indexOf(v) >= 0 && !read()) { mode = v; write(v); apply(); }
      });
    } catch (e) { /* ignore */ }
  }

  window.PERC_THEME = {
    modes: MODES,
    get: function () { return mode; },
    effective: effective,
    set: set,
    toggle: function () { set(effective() === 'dark' ? 'light' : 'dark'); },   // быстрый переключатель: явно светлая/тёмная
    onChange: function (fn) { listeners.push(fn); }
  };
})();
