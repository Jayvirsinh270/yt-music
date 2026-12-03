/**
 * auth.js — PIN & Passcode Security Controller for Linus
 */

window.LinusAuth = (() => {
  const STORAGE_KEY = 'linus_auth_token';
  const overlay = document.getElementById('linus-lock-overlay');
  const lockForm = document.getElementById('lock-form');
  const pinInput = document.getElementById('lock-pin-input');
  const errorMsg = document.getElementById('lock-error-msg');

  const settingsDialog = document.getElementById('pin-settings-dialog');
  const settingsCloseBtn = document.getElementById('pin-settings-close');
  const currentPinInput = document.getElementById('pin-current-input');
  const newPinInput = document.getElementById('pin-new-input');
  const savePinBtn = document.getElementById('pin-save-btn');
  const logoutBtn = document.getElementById('pin-logout-btn');
  const statusMsg = document.getElementById('pin-settings-status');

  let _wasLocked = false;

  // Purge any legacy localStorage session tokens (auth now relies on HttpOnly cookie)
  try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}

  // Check auth requirement on load
  async function checkAuthStatus() {
    try {
      const res = await fetch('/api/auth/status', { credentials: 'same-origin' }).then(r => r.json());

      if (res.auth_required && !res.authenticated) {
        _wasLocked = true;
        showLockOverlay();
      } else {
        hideLockOverlay();
      }
    } catch (e) {
      // Offline or error: do not block
    }
  }

  function showLockOverlay() {
    if (!overlay) return;
    overlay.classList.remove('hidden');
    if (errorMsg) errorMsg.classList.add('hidden');
    if (pinInput) {
      pinInput.value = '';
      setTimeout(() => pinInput.focus(), 100);
    }
  }

  function hideLockOverlay() {
    if (!overlay) return;
    overlay.classList.add('hidden');
  }

  // Handle PIN submission
  async function handleLogin() {
    const pin = (pinInput?.value || '').trim();
    if (!pin) return;

    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin })
      });
      const data = await res.json();

      if (res.ok && data.authenticated) {
        hideLockOverlay();
        window.showToast?.('🔓 Linus Unlocked');
        if (_wasLocked) {
          _wasLocked = false;
          window.location.reload();
        }
      } else {
        if (errorMsg) {
          errorMsg.textContent = data.message || 'Incorrect passcode. Try again.';
          errorMsg.classList.remove('hidden');
        }
        if (pinInput) {
          pinInput.select();
        }
      }
    } catch (e) {
      if (errorMsg) {
        errorMsg.textContent = 'Connection error. Please try again.';
        errorMsg.classList.remove('hidden');
      }
    }
  }

  // Settings: Save / Change / Clear PIN
  async function handleSavePin() {
    const currentPin = (currentPinInput?.value || '').trim();
    const newPin = (newPinInput?.value || '').trim();

    try {
      const res = await fetch('/api/auth/set-pin', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ old_pin: currentPin, new_pin: newPin })
      });
      const data = await res.json();

      if (res.ok) {
        if (statusMsg) {
          statusMsg.style.color = '#10b981';
          statusMsg.textContent = newPin ? '✅ Passcode enabled.' : '✅ Passcode removed.';
        }
        setTimeout(() => {
          settingsDialog?.close();
          if (statusMsg) statusMsg.textContent = '';
        }, 1200);
      } else {
        if (statusMsg) {
          statusMsg.style.color = '#ef4444';
          statusMsg.textContent = `❌ ${data.message || 'Failed to update passcode'}`;
        }
      }
    } catch (e) {
      if (statusMsg) {
        statusMsg.style.color = '#ef4444';
        statusMsg.textContent = '❌ Network error.';
      }
    }
  }

  async function handleLogout() {
    try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
    try {
      await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
    } catch (e) {}
    settingsDialog?.close();
    _wasLocked = true;
    showLockOverlay();
  }

  function init() {
    checkAuthStatus();

    lockForm?.addEventListener('submit', (e) => {
      e.preventDefault();
      handleLogin();
    });

    document.getElementById('sidebar-security-btn')?.addEventListener('click', () => {
      if (currentPinInput) currentPinInput.value = '';
      if (newPinInput) newPinInput.value = '';
      if (statusMsg) statusMsg.textContent = '';
      settingsDialog?.showModal();
    });

    settingsCloseBtn?.addEventListener('click', () => {
      settingsDialog?.close();
    });

    savePinBtn?.addEventListener('click', handleSavePin);
    logoutBtn?.addEventListener('click', handleLogout);
  }

  document.addEventListener('DOMContentLoaded', init);

  return {
    checkAuthStatus,
    showLockOverlay,
    hideLockOverlay,
    logout: handleLogout
  };
})();
