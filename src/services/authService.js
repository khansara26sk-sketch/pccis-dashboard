import apiClient from './api';
import { normalizeAuthUser } from '../utils/authValidation';

const normalizeAuthResponse = (data) => ({
  ...data,
  user: normalizeAuthUser(data?.user),
});

/**
 * Authentication Service
 * Communicates with actual backend endpoints:
 * - POST /api/auth/login
 * - POST /api/auth/register
 * - GET  /api/auth/me
 */

export const loginWithEmail = async (email, password) => {
  const response = await apiClient.post('/api/auth/login', {
    email: email.trim(),
    password: password,
  });
  return normalizeAuthResponse(response.data);
};


export const registerWithEmail = async (name, email, password) => {
  const response = await apiClient.post('/api/auth/register', {
    full_name: name.trim(),
    email: email.trim(),
    password: password,
  });
  return normalizeAuthResponse(response.data);
};


export const recordLogout = async (token) => {
  if (!token) {
    throw new Error('No active access token is available for logout auditing.');
  }

  await apiClient.post(
    '/api/auth/logout',
    {},
    {
      timeout: 5000,
      headers: { Authorization: `Bearer ${token}` },
    }
  );
};

export const fetchCurrentUser = async () => {
  const response = await apiClient.get('/api/auth/me');
  return normalizeAuthUser(response.data);
};
