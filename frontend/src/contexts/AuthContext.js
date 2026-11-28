import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import api, { clearAuthTokens, onSessionExpired } from '@/lib/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [unavailable, setUnavailable] = useState(false);

  const checkAuth = useCallback(async () => {
    setLoading(true);
    setUnavailable(false);
    try {
      const { data } = await api.get('/auth/me');
      setUser(data);
    } catch (error) {
      if ([401, 403].includes(error.response?.status)) setUser(false);
      else setUnavailable(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { checkAuth(); }, [checkAuth]);

  // The session could not be renewed (expired, revoked or password changed): show the sign-in screen.
  useEffect(() => onSessionExpired(() => { clearAuthTokens(); setUser(false); }), []);

  const login = async (email, password) => {
    const { data } = await api.post('/auth/login', { email, password }, { timeout: 90000 });
    // MFA-protected accounts get no session from the password alone; the caller must finish with verifyMfa().
    if (data.mfa_required) return { mfaRequired: true, mfaToken: data.mfa_token };
    const account = data.user || data;
    setUser(account);
    return account;
  };

  const verifyMfa = async (mfaToken, code) => {
    const { data } = await api.post('/auth/mfa/verify', { mfa_token: mfaToken, code }, { timeout: 90000 });
    const account = data.user || data;
    setUser(account);
    return account;
  };

  // Re-read the account (permissions, MFA state) without flashing the full-page loader.
  const refreshUser = useCallback(async () => {
    try {
      const { data } = await api.get('/auth/me');
      setUser(data);
      return data;
    } catch { return null; }
  }, []);

  const register = async (email, password, name) => {
    const { data } = await api.post('/auth/register', { email, password, name }, { timeout: 90000 });
    const account = data.user || data;
    setUser(account);
    return account;
  };

  const logout = async () => {
    try { await api.post('/auth/logout'); } catch {}
    clearAuthTokens();
    setUser(false);
  };

  return (
    <AuthContext.Provider value={{ user, loading, login, verifyMfa, register, logout, setUser, refreshUser }}>
      {unavailable ? <div role="alert" style={{ padding: 24 }}><p>AdminCore is temporarily unavailable or waking up. Your saved session has been kept.</p><button onClick={checkAuth}>Try connecting again</button></div> : children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
