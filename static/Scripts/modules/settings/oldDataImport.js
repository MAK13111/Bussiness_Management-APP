// =========================================================================
// modules/settings/oldDataImport.js
// Settings > "Import Old Data":
//   * overwrite the old_data table from an .xlsx file (with backup + restore)
//   * change the barcode counter (last_barcode)
// Server side: routes/setting.py + core/old_data_import.py
// =========================================================================

function _odiEsc(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

let _odiInfo = null;        // last info returned by /api/settings/old_data/info
let _odiBusy = false;       // true while an import is running

async function loadOldDataImportInfo() {
  try {
    const res = await fetch('/api/settings/old_data/info');
    const info = await res.json();
    if (!res.ok) throw new Error(info.error || 'Could not load info');
    _odiInfo = info;
    _odiRenderInfo(info);
  } catch (err) {
    console.error('Error loading old data info:', err);
  }
}

function _odiSet(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

function _odiRenderInfo(info) {
  const fmtN = n => (n == null ? '—' : Number(n).toLocaleString('en-IN'));
  _odiSet('odi-current-rows', fmtN(info.old_data_rows));
  _odiSet('odi-last-barcode', fmtN(info.last_barcode));
  _odiSet('odi-next-barcode', fmtN(info.next_barcode));
  _odiSet('odi-max-old-barcode', info.max_old_data_barcode == null ? 'none' : fmtN(info.max_old_data_barcode));
  _odiSet('odi-max-purchase-barcode', info.max_purchase_barcode ? fmtN(info.max_purchase_barcode) : 'none');
  const input = document.getElementById('odi-new-last-barcode');
  if (input && document.activeElement !== input) input.value = info.last_barcode;

  const warn = document.getElementById('odi-barcode-warn');
  if (warn) {
    const list = info.warnings || [];
    warn.style.display = list.length ? 'block' : 'none';
    warn.innerHTML = list.map(w => '⚠ ' + _odiEsc(w)).join('<br>');
  }

  // ── Lock the import button if any sales have been recorded ─────────────────
  const soldCount = info.sold_items_count || 0;
  const btn       = document.getElementById('odi-overwrite-btn');
  const fileInput = document.getElementById('odi-file');
  let   lockNotice = document.getElementById('odi-import-lock-notice');

  if (soldCount >= 1) {
    // Disable controls
    if (btn) {
      btn.disabled = true;
      btn.style.opacity = '0.45';
      btn.style.cursor  = 'not-allowed';
      btn.title = 'Import is disabled because sales have already been recorded.';
    }
    if (fileInput) {
      fileInput.disabled = true;
      fileInput.style.opacity = '0.45';
      fileInput.style.cursor  = 'not-allowed';
    }
    // Show lock notice (create it once if not present)
    if (!lockNotice) {
      lockNotice = document.createElement('div');
      lockNotice.id = 'odi-import-lock-notice';
      lockNotice.style.cssText = [
        'margin-top:10px',
        'padding:10px 14px',
        'border-radius:8px',
        'background:var(--color-background-danger,#fef2f2)',
        'color:var(--color-text-danger,#dc2626)',
        'font-size:13px',
        'line-height:1.5',
        'display:flex',
        'align-items:flex-start',
        'gap:8px'
      ].join(';');
      lockNotice.innerHTML = '<span style="font-size:16px;flex-shrink:0">🔒</span>' +
        '<span><b>Import Disabled</b> — Sales have already been recorded (' +
        Number(soldCount).toLocaleString('en-IN') + ' sold item' + (soldCount === 1 ? '' : 's') + '). ' +
        'Old Data can only be imported when the Sold Items table is empty.</span>';
      if (btn) btn.insertAdjacentElement('afterend', lockNotice);
    } else {
      // Update count in existing notice
      lockNotice.style.display = '';
      const span = lockNotice.querySelector('span:last-child');
      if (span) {
        span.innerHTML = '<b>Import Disabled</b> — Sales have already been recorded (' +
          Number(soldCount).toLocaleString('en-IN') + ' sold item' + (soldCount === 1 ? '' : 's') + '). ' +
          'Old Data can only be imported when the Sold Items table is empty.';
      }
    }
  } else {
    // Enable controls (no sales yet)
    if (btn) {
      btn.disabled = false;
      btn.style.opacity = '';
      btn.style.cursor  = '';
      btn.title = '';
    }
    if (fileInput) {
      fileInput.disabled = false;
      fileInput.style.opacity = '';
      fileInput.style.cursor  = '';
    }
    if (lockNotice) lockNotice.style.display = 'none';
  }
  // ── End lock logic ──────────────────────────────────────────────────────────
}

// ── Last barcode ───────────────────────────────────────────────────────────
async function saveLastBarcode(force = false) {
  const input = document.getElementById('odi-new-last-barcode');
  const value = (input ? input.value : '').trim();
  if (!/^\d+$/.test(value)) {
    showToast('Enter the last barcode as a whole number (digits only)', '#ef4444');
    return;
  }
  const current = _odiInfo ? _odiInfo.last_barcode : '?';
  if (!force) {
    const next = Number(value) + 1;
    if (!confirm(`Change the last barcode from ${current} to ${value}?\n\nThe next purchase will create barcodes starting from ${next}.`)) return;
  }
  try {
    const res = await fetch('/api/settings/last_barcode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ last_barcode: value, force: force })
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 409 && data.status === 'needs_confirm') {
      if (confirm('⚠️ ' + data.message)) return saveLastBarcode(true);
      return;
    }
    if (!res.ok) {
      showToast(data.error || data.message || 'Could not update the last barcode', '#ef4444', 5000);
      return;
    }
    showToast(`Last barcode updated to ${data.last_barcode} (next: ${data.next_barcode})`);
    loadOldDataImportInfo();
  } catch (err) {
    showToast('Could not update the last barcode', '#ef4444');
  }
}

// ── Overwrite old data ─────────────────────────────────────────────────────
function _odiStepIcon(status) {
  switch (status) {
    case 'ok':       return '<span style="color:var(--color-text-success);font-weight:700">✓</span>';
    case 'failed':   return '<span style="color:var(--color-text-danger);font-weight:700">✗</span>';
    case 'restored': return '<span style="color:var(--color-text-info);font-weight:700">↺</span>';
    case 'skipped':  return '<span style="color:var(--color-text-tertiary)">–</span>';
    default:         return '<span style="color:var(--color-text-tertiary)">○</span>';
  }
}

function _odiRenderResult(data) {
  const box = document.getElementById('odi-result');
  if (!box) return;
  const ok = !!data.ok;
  const bg = ok ? 'var(--color-background-success)' : 'var(--color-background-danger)';
  const fg = ok ? 'var(--color-text-success)' : 'var(--color-text-danger)';
  const steps = (data.steps || []).map(s => `
    <div style="display:flex;gap:10px;padding:6px 0;border-bottom:0.5px solid var(--color-border-tertiary);font-size:13px">
      <div style="width:16px;text-align:center">${_odiStepIcon(s.status)}</div>
      <div style="flex:1">
        <div style="color:var(--color-text-primary)">${_odiEsc(s.label)}</div>
        ${s.detail ? `<div style="font-size:12px;color:${s.status === 'failed' ? 'var(--color-text-danger)' : 'var(--color-text-secondary)'};word-break:break-word">${_odiEsc(s.detail)}</div>` : ''}
      </div>
    </div>`).join('');
  const warns = (data.warnings || []).map(w =>
    `<div style="margin-top:10px;padding:10px 12px;border-radius:8px;background:var(--color-background-info);color:var(--color-text-info);font-size:12px">⚠ ${_odiEsc(w)}</div>`
  ).join('');
  box.style.display = 'block';
  box.innerHTML = `
    <div style="padding:10px 12px;border-radius:8px;background:${bg};color:${fg};font-size:13px;font-weight:500;word-break:break-word">${_odiEsc(data.message || (ok ? 'Done' : 'Import failed'))}</div>
    <div style="margin-top:10px">${steps}</div>
    ${warns}`;
}

async function overwriteOldData() {
  if (_odiBusy) return;
  // Extra guard: refuse if the button is disabled (sales already recorded)
  const _guardBtn = document.getElementById('odi-overwrite-btn');
  if (_guardBtn && _guardBtn.disabled) {
    showToast('Import is disabled — sales have already been recorded.', '#ef4444', 4000);
    return;
  }
  const fileInput = document.getElementById('odi-file');
  if (!fileInput || !fileInput.files || fileInput.files.length === 0) {
    showToast('Please choose an .xlsx file first', '#ef4444'); return;
  }
  const file = fileInput.files[0];
  if (!/\.xlsx$/i.test(file.name)) {
    showToast('Only .xlsx files are supported', '#ef4444'); return;
  }
  const rows = _odiInfo ? Number(_odiInfo.old_data_rows).toLocaleString('en-IN') : 'the current';
  if (!confirm(
    `⚠️ Overwrite Old Data?\n\n` +
    `This will REPLACE all ${rows} existing Old Data rows with the contents of:\n${file.name}\n\n` +
    `Before anything is changed, the existing old_data table is backed up into the 'backups' folder. ` +
    `If the import fails for any reason, the backup is restored automatically.\n\n` +
    `Do you want to continue?`
  )) return;

  const btn = document.getElementById('odi-overwrite-btn');
  const box = document.getElementById('odi-result');
  _odiBusy = true;
  if (btn) { btn.disabled = true; btn.style.opacity = '0.6'; btn.innerHTML = '<i class="ti ti-loader-2"></i> Importing...'; }
  if (box) {
    box.style.display = 'block';
    box.innerHTML = '<div style="font-size:13px;color:var(--color-text-secondary)">Checking the file, backing up and importing. Please wait and do not close this page...</div>';
  }
  const _beforeUnload = (e) => { e.preventDefault(); e.returnValue = ''; };
  window.addEventListener('beforeunload', _beforeUnload);

  try {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/settings/old_data/import', { method: 'POST', body: fd });
    let data = null;
    try { data = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!data) {
      data = { ok: false, message: res.status === 413
        ? 'The file is too large.'
        : `The server returned an unexpected response (HTTP ${res.status}).`, steps: [] };
    } else if (res.status === 401) {
      data = { ok: false, message: 'Your session has expired. Please log in again.', steps: [] };
    } else if (!data.message && data.error) {
      data.message = data.error;
    }
    _odiRenderResult(data);
    if (data.ok) {
      showToast(`Old data overwritten: ${data.rows_imported} rows imported`);
      fileInput.value = '';
    } else {
      showToast('Old data import failed - see details below', '#ef4444', 5000);
    }
  } catch (err) {
    _odiRenderResult({ ok: false, message: 'Network error - the server could not be reached. Please check Old Data before trying again.', steps: [] });
    showToast('Network error during import', '#ef4444');
  } finally {
    window.removeEventListener('beforeunload', _beforeUnload);
    _odiBusy = false;
    if (btn) { btn.disabled = false; btn.style.opacity = ''; btn.innerHTML = '<i class="ti ti-upload"></i> Overwrite Data'; }
    loadOldDataImportInfo();
  }
}