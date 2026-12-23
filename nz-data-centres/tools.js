(function () {
  'use strict';

  // 1. Dashboard filters + instant search across projects & operating facilities
  var board = document.getElementById('board');
  if (board) {
    var state = { status: 'all', op: 'all', q: '' };
    var cards = Array.prototype.slice.call(board.querySelectorAll('.pcard'));
    var cols = Array.prototype.slice.call(board.querySelectorAll('.col'));
    var chips = Array.prototype.slice.call(document.querySelectorAll('.chip'));
    var sh = document.getElementById('showing');
    var searchInput = document.getElementById('dc-search');
    var facRows = Array.prototype.slice.call(document.querySelectorAll('#facilities tbody tr'));

    function applyFilters() {
      var q = state.q.trim().toLowerCase();
      var shown = 0;
      cards.forEach(function (el) {
        var statusOk = state.status === 'all' || el.getAttribute('data-status') === state.status;
        var opOk = state.op === 'all' || el.getAttribute('data-op') === state.op;
        var qOk = !q || el.textContent.toLowerCase().indexOf(q) !== -1;
        var ok = statusOk && opOk && qOk;
        el.classList.toggle('is-hidden', !ok);
        if (ok) shown++;
      });
      cols.forEach(function (col) {
        var statusMatch = state.status === 'all' || col.getAttribute('data-col') === state.status;
        var hasVisible = !!col.querySelector('.pcard:not(.is-hidden)');
        col.classList.toggle('is-hidden', !statusMatch || !hasVisible);
      });
      var facShown = 0;
      facRows.forEach(function (tr) {
        var ok = !q || tr.textContent.toLowerCase().indexOf(q) !== -1;
        tr.classList.toggle('is-hidden', !ok);
        if (ok) facShown++;
      });
      chips.forEach(function (c) {
        var on = c.getAttribute('data-status') === state.status;
        c.classList.toggle('is-active', on);
        c.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      if (sh) {
        var extra = q ? (' (' + facShown + ' of ' + facRows.length + ' operating facilities match)') : '';
        sh.textContent = 'Showing ' + shown + ' of ' + cards.length + ' projects' + extra;
      }
      return { projects: shown, facilities: facShown };
    }

    document.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.chip') : null;
      if (!b) return;
      state.status = b.getAttribute('data-status');
      applyFilters();
    });
    document.addEventListener('change', function (e) {
      if (e.target && e.target.id === 'op-filter') { state.op = e.target.value; applyFilters(); }
    });
    if (searchInput) {
      searchInput.addEventListener('input', function () {
        state.q = searchInput.value || '';
        applyFilters();
      });
    }
    applyFilters();
  }

  // 2. NZ MW Scale Calculator
  var calc = document.querySelector('[data-scale-calc]');
  if (calc) {
    var slider = document.getElementById('calc-mw-slider');
    var mwVal = document.getElementById('calc-mw-val');
    var homesEl = document.getElementById('calc-homes');
    var gwhEl = document.getElementById('calc-gwh');
    var tiwaiEl = document.getElementById('calc-tiwai');
    var nzEl = document.getElementById('calc-nz');
    var discWrap = document.getElementById('calc-disclosure');
    var projLink = document.getElementById('calc-proj-link');
    var badgesEl = document.getElementById('calc-badges');
    var presets = Array.prototype.slice.call(calc.querySelectorAll('.calc-preset'));
    var lfBtns = Array.prototype.slice.call(calc.querySelectorAll('.lf-btn'));
    var cState = { mw: parseInt(slider.value, 10) || 300, lf: 0.80, projectId: 'datagrid-makarewa' };

    function fmtNum(n) { return Math.round(n).toLocaleString('en-US'); }

    function updateCalc() {
      var gwh = Math.round(cState.mw * 8.76 * cState.lf);
      var homes = (gwh * 1000000) / 7500;
      var tiwai = (cState.mw / 572) * 100;
      var nzPct = (gwh / 40000) * 100;
      mwVal.textContent = cState.mw + ' MW';
      homesEl.textContent = '~' + fmtNum(homes);
      gwhEl.textContent = fmtNum(gwh) + ' GWh/yr';
      tiwaiEl.textContent = tiwai.toFixed(1) + '%';
      nzEl.textContent = nzPct.toFixed(2) + '%';
    }

    function setDisclosure(btn) {
      if (!discWrap) return;
      if (!btn) {
        discWrap.style.display = 'none';
        return;
      }
      discWrap.style.display = '';
      projLink.textContent = btn.getAttribute('data-name');
      projLink.setAttribute('href', btn.getAttribute('data-href'));
      var items = [
        ['Consent notes', btn.getAttribute('data-consent') === '1'],
        ['Builder', btn.getAttribute('data-builder') === '1'],
        ['Power / Grid', btn.getAttribute('data-power') === '1'],
        ['Timeline', btn.getAttribute('data-timeline') === '1']
      ];
      badgesEl.innerHTML = items.map(function (it) {
        return '<span class="cd-tag ' + (it[1] ? 'is-ok' : 'is-nd') + '">' + it[0] + (it[1] ? '' : ': n/d') + '</span>';
      }).join('');
    }

    presets.forEach(function (btn) {
      btn.addEventListener('click', function () {
        presets.forEach(function (b) { b.classList.toggle('is-active', b === btn); b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'); });
        cState.mw = parseInt(btn.getAttribute('data-mw'), 10);
        cState.projectId = btn.getAttribute('data-id');
        slider.value = cState.mw;
        setDisclosure(btn);
        updateCalc();
      });
    });

    slider.addEventListener('input', function () {
      cState.mw = parseInt(slider.value, 10);
      cState.projectId = 'custom';
      presets.forEach(function (b) { b.classList.remove('is-active'); b.setAttribute('aria-pressed', 'false'); });
      setDisclosure(null);
      updateCalc();
    });

    lfBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        lfBtns.forEach(function (b) { b.classList.toggle('is-active', b === btn); b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'); });
        cState.lf = parseFloat(btn.getAttribute('data-lf'));
        updateCalc();
      });
    });

    if (presets[0]) setDisclosure(presets[0]);
    updateCalc();
  }

})();
