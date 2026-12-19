import React, { useState, useEffect } from 'react';
import { ElabApi } from './api/elabApi';
import Auth from './components/Auth';
import Dashboard from './components/Dashboard';
import Uploader from './components/Uploader';
import LanguageToggle from './components/LanguageToggle';
import AddonsPage from './components/AddonsPage';
import { useLang } from './constants/lang';
import { applyStoredTheme } from './addons/theme';
import { proxyBaseFor } from './utils/proxyBase';
import { clearUploadCache } from './utils/lazyImages';
import './index.css';

applyStoredTheme();

function App() {
  const [api, setApi] = useState(null);
  const [view, setView] = useState('loading'); // loading, auth, dashboard, uploader, addons
  const [prevView, setPrevView] = useState('dashboard');
  const [selectedExperiment, setSelectedExperiment] = useState(null);
  const lang = useLang();
  // On mobile, hide the fixed top bar when scrolling down, show it when
  // scrolling up. On desktop it stays visible.
  const [barHidden, setBarHidden] = useState(false);

  const openAddons = () => {
    if (view !== 'addons') setPrevView(view);
    setView('addons');
  };
  const closeAddons = () => setView(prevView || 'dashboard');

  useEffect(() => {
    let lastY = window.scrollY || 0;
    const onScroll = () => {
      const isMobile = window.innerWidth <= 600;
      if (!isMobile) { setBarHidden(false); lastY = window.scrollY || 0; return; }
      const y = window.scrollY || 0;
      if (y < 40) setBarHidden(false);            // near the top: always show
      else if (y > lastY + 4) setBarHidden(true);  // scrolling down: hide
      else if (y < lastY - 4) setBarHidden(false); // scrolling up: show
      lastY = y;
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
  }, []);

  useEffect(() => {
    // Credentials are never kept in the browser. Remove anything left behind
    // by earlier versions that cached the API key in localStorage.
    try {
      localStorage.removeItem('elab_url');
      localStorage.removeItem('elab_key');
    } catch (e) { /* ignore */ }

    // Restore the connected state from the server-side session, if any.
    fetch('/api/profiles/active', { credentials: 'include' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (profile) {
        if (profile && profile.server_url) {
          initApi(proxyBaseFor(profile.server_url));
        } else {
          setView('auth');
        }
      })
      .catch(function () { setView('auth'); });
  }, []);

  const initApi = async (proxyBase) => {
    clearUploadCache();   // a new connection never reuses images loaded under the previous one
    const newApi = new ElabApi(proxyBase);
    setApi(newApi);
    try {
      await newApi.checkAuth();
      setView('dashboard');
    } catch (e) {
      // Session or connection is no longer valid: start over at the auth screen.
      setView('auth');
    }
  };

  // Called by Auth after POST /api/profiles/{id}/connect succeeded.
  const handleLogin = (proxyBase) => {
    initApi(proxyBase);
  };

  const handleLogout = async () => {
    try {
      await fetch('/api/profiles/disconnect', { method: 'POST', credentials: 'include' });
    } catch (e) { /* ignore: the auth screen re-checks state anyway */ }
    clearUploadCache();
    setApi(null);
    setView('auth');
  };

  const handleSelectExperiment = (exp) => {
    setSelectedExperiment(exp);
    setView('uploader');
  };

  const handleBackToDashboard = () => {
    setSelectedExperiment(null);
    setView('dashboard');
  };

  if (view === 'loading') {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100vh' }}>
        <LanguageToggle />
        {lang === 'ja' ? '読み込み中...' : 'Loading...'}
      </div>
    );
  }

  const showAddonsIcon = view !== 'auth' && view !== 'addons';

  return (
    <div className="app-container">
      <div style={{ position: 'fixed', top: '6px', right: '6px', zIndex: 2000, display: 'flex', gap: '6px', alignItems: 'center', transform: barHidden ? 'translateY(-160%)' : 'translateY(0)', transition: 'transform 0.25s ease' }}>
        {showAddonsIcon && (
          <button
            onClick={openAddons}
            title={lang === 'ja' ? 'アドオン' : 'Addons'}
            style={{ padding: '3px 8px', backgroundColor: 'var(--color-lightest)', border: '1px solid var(--color-light)', borderRadius: '7px', boxShadow: '0 1px 3px rgba(0,0,0,0.2)', cursor: 'pointer', fontSize: '15px', lineHeight: 1 }}
          >
            🧩
          </button>
        )}
        <LanguageToggle inline={true} />
      </div>
      {view === 'auth' && <Auth onLogin={handleLogin} />}
      {view === 'dashboard' && (
        <Dashboard
          api={api}
          onSelectExperiment={handleSelectExperiment}
          onLogout={handleLogout}
        />
      )}
      {view === 'uploader' && selectedExperiment && (
        <Uploader
          api={api}
          experiment={selectedExperiment}
          onBack={handleBackToDashboard}
        />
      )}
      {view === 'addons' && <AddonsPage onBack={closeAddons} />}
      {/* Product / provenance footer. "developed at NAIST" is a statement of
          fact; "for eLabFTW" is descriptive use of the eLabFTW® trademark
          (Deltablot SASU); the project is independent. */}
      <footer style={{ textAlign: 'center', padding: '18px 12px 24px', fontSize: '12px', color: 'var(--color-light)', lineHeight: 1.6 }}>
        <div style={{ fontWeight: '600', color: 'var(--color-primary)' }}>BenchLens · developed at NAIST</div>
        <div>for eLabFTW® · an independent project, not affiliated with Deltablot SASU</div>
      </footer>
    </div>
  );
}

export default App;
