
import React, { useState } from 'react';
import { GoogleLogin } from '@react-oauth/google';
import { AlertCircle, Loader2 } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { useToast } from '../../context/ToastContext';

export default function GoogleAuthButton({ onSuccessRedirect, onError }) {
  const { loginWithGoogle } = useAuth();
  const { addToast } = useToast();

  const [isLoading, setIsLoading] = useState(false);
  const [configError, setConfigError] = useState(null);

  const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID;
  const isPlaceholderId =
    !clientId ||
    clientId.includes('your-google-client-id') ||
    clientId.includes('placeholder-client-id');

  const handleGoogleSuccess = async (credentialResponse) => {
    const credential = credentialResponse?.credential;

    if (!credential) {
      const message = 'Google did not return a valid ID credential.';
      setConfigError({
        title: 'Google Authentication Error',
        message,
      });
      if (onError) onError(message);
      return;
    }

    setIsLoading(true);
    setConfigError(null);

    try {
      // Send Google's ID token to the backend for verification.
      await loginWithGoogle(credential);

      addToast({
        title: 'Authentication Successful',
        message: 'Signed in with your verified Google account.',
        type: 'success',
      });

      if (onSuccessRedirect) onSuccessRedirect();
    } catch (err) {
      const errorMsg =
        err.response?.data?.detail ||
        err.message ||
        'Google authentication failed. Please try again.';

      setConfigError({
        title: 'Google Auth Error',
        message: errorMsg,
      });

      if (onError) onError(errorMsg);
    } finally {
      setIsLoading(false);
    }
  };

  const handleGoogleError = () => {
    const message = 'Google sign-in failed or was cancelled.';

    addToast({
      title: 'Google Login Failed',
      message,
      type: 'warning',
    });
  };

  if (isPlaceholderId) {
    return (
      <div className="p-3 rounded-xl border border-amber-500/20 bg-amber-50/70 dark:bg-amber-950/20 text-xs">
        <p className="font-semibold text-amber-700">
          Google Client ID is not configured.
        </p>
        <p className="mt-1">
          Add your OAuth Client ID to the frontend .env file.
        </p>
      </div>
    );
  }

  return (
    <div className="w-full space-y-3">
      <div className={isLoading ? 'pointer-events-none opacity-60' : ''}>
        <GoogleLogin
          onSuccess={handleGoogleSuccess}
          onError={handleGoogleError}
          theme="outline"
          size="large"
          text="continue_with"
          shape="rectangular"
          width="100%"
        />
      </div>

      {isLoading && (
        <div className="flex items-center justify-center gap-2 text-xs text-green-700">
          <Loader2 className="w-4 h-4 animate-spin" />
          Verifying with backend...
        </div>
      )}

      {configError && (
        <div className="p-3 rounded-xl border border-amber-500/20 bg-amber-50/70 dark:bg-amber-950/20 text-xs space-y-1">
          <div className="flex items-center gap-1.5 font-semibold text-amber-700">
            <AlertCircle className="w-4 h-4" />
            {configError.title}
          </div>
          <p>{configError.message}</p>
        </div>
      )}
    </div>
  );
}
