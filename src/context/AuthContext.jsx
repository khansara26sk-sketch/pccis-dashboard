import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import {
  loginWithEmail,
  registerWithEmail,
  fetchCurrentUser,
  recordLogout,
} from '../services/authService';
import { normalizeAuthUser } from '../utils/authValidation';
import { AUTH_SESSION_INVALID_EVENT } from '../services/api';

const AuthContext = createContext();
const AUTHORIZED_ROLES = ['Admin', 'Senior Officer', 'Inspector'];

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem('pccis_token') || null);
  const [user, setUser] = useState(() => {
    const saved = localStorage.getItem('pccis_user');
    try {
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const [isLoading, setIsLoading] = useState(true);
  const [isSessionValidated, setIsSessionValidated] = useState(false);

  const clearAuthSession = useCallback(() => {
    setToken(null);
    setUser(null);
    setIsSessionValidated(false);
    localStorage.removeItem('pccis_token');
    localStorage.removeItem('pccis_user');
  }, []);

  useEffect(() => {
    window.addEventListener(AUTH_SESSION_INVALID_EVENT, clearAuthSession);
    return () => {
      window.removeEventListener(AUTH_SESSION_INVALID_EVENT, clearAuthSession);
    };
  }, [clearAuthSession]);

  // Validate existing session on mount
  useEffect(() => {
    let isMounted = true;
    async function validateSession() {
      if (!token) {
        if (isMounted) {
          setIsSessionValidated(false);
          setIsLoading(false);
        }
        return;
      }
      try {
        const userData = await fetchCurrentUser();
        if (!userData || !AUTHORIZED_ROLES.includes(userData.role)) {
          throw new Error('The server returned an invalid authenticated user.');
        }
        if (isMounted) {
          setUser(userData);
          setIsSessionValidated(true);
          localStorage.setItem('pccis_user', JSON.stringify(userData));
        }
      } catch (err) {
        if (err?.status === 401 && isMounted) {
          clearAuthSession();
          return;
        }

        if (isMounted) setIsSessionValidated(false);
        console.warn('Authentication token expired or backend unreachable:', err.message);
      } finally {
        if (isMounted) setIsLoading(false);
      }
    }
    validateSession();
    return () => { isMounted = false; };
  }, [token, clearAuthSession]);

  const saveAuthSession = (authResponse) => {
    const receivedToken = authResponse?.access_token || authResponse?.token;
    const receivedUser = normalizeAuthUser(authResponse?.user);

    if (
      typeof receivedToken !== 'string' ||
      !receivedToken ||
      !receivedUser ||
      !AUTHORIZED_ROLES.includes(receivedUser.role)
    ) {
      throw new Error('The server returned an invalid authentication session.');
    }

    setToken(receivedToken);
    setIsSessionValidated(true);
    localStorage.setItem('pccis_token', receivedToken);
    setUser(receivedUser);
    localStorage.setItem('pccis_user', JSON.stringify(receivedUser));
  };

  const login = async (email, password) => {
    const data = await loginWithEmail(email, password);
    saveAuthSession(data);
    return data;
  };

  const signup = async (name, email, password) => {
    const data = await registerWithEmail(name, email, password);
    saveAuthSession(data);
    return data;
  };

  const logout = async () => {
    const tokenToAudit =
      token || localStorage.getItem('pccis_token');
    clearAuthSession();

    try {
      await recordLogout(tokenToAudit);
      return { serverLogoutSucceeded: true };
    } catch (err) {
      console.warn('Server logout audit failed; local session was cleared:', err.message);
      return { serverLogoutSucceeded: false };
    }
  };

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        isAuthenticated: !!token && isSessionValidated,
        isLoading,
        isSessionValidated,
        login,
        signup,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
