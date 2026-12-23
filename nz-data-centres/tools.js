(function () {
  'use strict';

  function track(event, props) {
    try {
      if (window.posthog && typeof window.posthog.capture === 'function') {
        window.posthog.capture(event, props);
      }
    } catch (e) {}
  }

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
    var searchTimer = null;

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
        var res = applyFilters();
        clearTimeout(searchTimer);
        var trimmed = state.q.trim();
        if (trimmed.length >= 2) {
          searchTimer = setTimeout(function () {
            track('nz_dc_search', {
              query: trimmed.slice(0, 80),
              project_matches: res.projects,
              facility_matches: res.facilities,
              zero_results: (res.projects + res.facilities) === 0
            });
          }, 900);
        }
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
    var reactMsg = document.getElementById('calc-react-msg');
    var presets = Array.prototype.slice.call(calc.querySelectorAll('.calc-preset'));
    var lfBtns = Array.prototype.slice.call(calc.querySelectorAll('.lf-btn'));
    var reactBtns = Array.prototype.slice.call(calc.querySelectorAll('.react-btn'));
    var cState = { mw: parseInt(slider.value, 10) || 300, lf: 0.80, projectId: 'datagrid-makarewa' };

    function fmtNum(n) { return Math.round(n).toLocaleString('en-US'); }

    function updateCalc() {
      var gwh = cState.mw * 8.76 * cState.lf;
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
        ['Consent', btn.getAttribute('data-consent') === '1'],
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
        if (reactMsg) reactMsg.textContent = '';
        reactBtns.forEach(function (r) { r.classList.remove('is-active'); });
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

    reactBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var val = btn.getAttribute('data-react');
        reactBtns.forEach(function (b) { b.classList.toggle('is-active', b === btn); });
        track('nz_dc_scale_reaction', { project_id: cState.projectId, mw: cState.mw, load_factor: cState.lf, reaction: val });
        if (reactMsg) reactMsg.textContent = 'Thanks — anonymous reaction recorded.';
      });
    });

    if (presets[0]) setDisclosure(presets[0]);
    updateCalc();
  }

  // 3. 10-second anonymous NZ Community Pulse polls
  Array.prototype.slice.call(document.querySelectorAll('[data-pulse]')).forEach(function (root) {
    var key = 'nz_dc_pulse_' + (root.getAttribute('data-pulse-key') || 'global');
    var pageType = root.getAttribute('data-page-type') || 'page';
    var subject = root.getAttribute('data-subject') || 'New Zealand';
    var regSel = root.querySelector('[data-pulse-region]');
    var stanceBtns = Array.prototype.slice.call(root.querySelectorAll('[data-stance]'));
    var topicBtns = Array.prototype.slice.call(root.querySelectorAll('[data-topic]'));
    var submitBtn = root.querySelector('.pulse-submit');
    var statusEl = root.querySelector('.pulse-status');
    var selectedStance = '';
    var selectedTopics = [];

    try {
      var saved = localStorage.getItem(key);
      if (saved && statusEl) {
        statusEl.textContent = 'You already shared an anonymous response on this page — thank you! (You can submit again to update.)';
      }
    } catch (e) {}

    stanceBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        selectedStance = btn.getAttribute('data-stance');
        stanceBtns.forEach(function (b) {
          var on = b === btn;
          b.classList.toggle('is-active', on);
          b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
      });
    });

    topicBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var val = btn.getAttribute('data-topic');
        var idx = selectedTopics.indexOf(val);
        if (idx !== -1) {
          selectedTopics.splice(idx, 1);
          btn.classList.remove('is-active');
          btn.setAttribute('aria-pressed', 'false');
        } else {
          if (selectedTopics.length >= 2) {
            var oldest = selectedTopics.shift();
            topicBtns.forEach(function (b) {
              if (b.getAttribute('data-topic') === oldest) {
                b.classList.remove('is-active');
                b.setAttribute('aria-pressed', 'false');
              }
            });
          }
          selectedTopics.push(val);
          btn.classList.add('is-active');
          btn.setAttribute('aria-pressed', 'true');
        }
      });
    });

    if (submitBtn) {
      submitBtn.addEventListener('click', function () {
        var region = regSel ? regSel.value : '';
        if (!region || !selectedStance) {
          if (statusEl) statusEl.textContent = 'Please select your region and overall view first.';
          return;
        }
        track('nz_dc_community_pulse', {
          page_path: window.location.pathname,
          page_type: pageType,
          subject: subject,
          user_region: region,
          stance: selectedStance,
          priorities: selectedTopics.slice()
        });
        try { localStorage.setItem(key, '1'); } catch (e) {}
        if (statusEl) {
          statusEl.textContent = 'Thank you — your anonymous response has been recorded. Aggregated results will be published on the Community Views page.';
        }
      });
    }
  });

  // 4. Anonymous 1-line Question / Update Suggestion Box
  Array.prototype.slice.call(document.querySelectorAll('[data-ask-form]')).forEach(function (wrap) {
    var form = wrap.querySelector('form');
    var input = wrap.querySelector('.ask-input');
    var msg = wrap.querySelector('.ask-msg');
    var ctx = wrap.getAttribute('data-ask-context') || 'page';
    if (!form || !input) return;
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var txt = (input.value || '').trim();
      if (txt.length < 4) {
        if (msg) msg.textContent = 'Please enter a short question or site name (at least 4 characters).';
        return;
      }
      track('nz_dc_question_suggestion', {
        page_path: window.location.pathname,
        context: ctx,
        prompt: txt.slice(0, 240)
      });
      input.value = '';
      if (msg) msg.textContent = 'Thanks — your anonymous suggestion has been logged for future updates.';
    });
  });
})();
