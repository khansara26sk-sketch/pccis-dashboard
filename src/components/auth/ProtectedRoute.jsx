import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { Loader2 } from 'lucide-react';
import {
  getDashboardPathForRole,
  isRoleAllowed,
} from '../../utils/dashboardNavigation';

export default function ProtectedRoute({ children, allowedRoles }) {
  const { isAuthenticated, isLoading, user } = useAuth();
  const location = useLocation();

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F7FAF7] dark:bg-[#101713]">
        <div className="flex flex-col items-center gap-3">
          <Loader2 className="w-8 h-8 text-[#15803D] dark:text-[#4ADE80] animate-spin" />
          <p className="text-xs text-[#647067] dark:text-[#A3B3A6] font-medium">
            Verifying your account...
          </p>
        </div>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (!isRoleAllowed(user?.role, allowedRoles)) {
    return <Navigate to={getDashboardPathForRole(user?.role)} replace />;
  }

  return children;
}
