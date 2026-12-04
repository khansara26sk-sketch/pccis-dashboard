import React, { useState, useEffect, useCallback } from 'react';
import { Link } from 'react-router-dom';
import {
  FileText,
  Download,
  Printer,
  Calendar,
  AlertTriangle,
  Clock,
  Scale,
  PlusCircle,
  WifiOff,
  RefreshCw,
  Loader2
} from 'lucide-react';
import StatCard from '../components/common/StatCard';
import ActivityLineChart from '../components/charts/ActivityLineChart';
import ComplianceDonutChart from '../components/charts/ComplianceDonutChart';
import { fetchReportsData } from '../services/dashboardService';
import { printDocument, exportToCSV } from '../utils/exportUtils';
import { useToast } from '../context/ToastContext';

import {
  fetchInspectionReport,
  downloadInspectionReportPDF,
} from '../services/dashboardService.js';

import { fetchInspectionsList } from '../services/inspectionService.js';

export default function Reports() {
  const { addToast } = useToast();
  const [reportData, setReportData] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isOffline, setIsOffline] = useState(false);
  const [errorMessage, setErrorMessage] = useState(null);

  const [inspectionList, setInspectionList] = useState([]);
  const [selectedInspectionId, setSelectedInspectionId] = useState('');
  const [inspectionReport, setInspectionReport] = useState(null);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState('');

  // Reporting period
  const [dateRange, setDateRange] = useState('Last 30 Days');

  const loadReports = useCallback(async () => {
    setIsLoading(true);
    setIsOffline(false);
    setErrorMessage(null);
    try {
      const res = await fetchReportsData({ range: dateRange });
      setReportData(res.data);
    } catch (err) {
      console.warn('[Reports] API query failed:', err.message);
      const isNetwork = Boolean(err.isNetworkError || !err.status);
      setIsOffline(isNetwork);
      setErrorMessage(
        isNetwork
          ? 'Cannot reach backend at http://127.0.0.1:8000. Start FastAPI server to generate live reports.'
          : err.message || 'Failed to fetch reporting analytics.'
      );
      setReportData(null);
    } finally {
      setIsLoading(false);
    }
  }, [dateRange]);

  useEffect(() => {
    loadReports();
  }, [loadReports]);

  const handleExportCSV = () => {
    if (!reportData || !reportData.trends || reportData.trends.length === 0) {
      addToast({
        title: 'Export Unavailable',
        message: 'No live inspection records available to export.',
        type: 'warning',
      });
      return;
    }
    const exportRows = reportData.trends.map((t) => ({
      Date: t.date,
      Screenings: t.inspections,
      PotentialIssues: t.issues,
    }));
    exportToCSV(exportRows, `PCCIS-Screening-Report-${dateRange.replace(/\s+/g, '_')}.csv`);
    addToast({
      title: 'Report Downloaded',
      message: 'Compliance metrics exported to CSV successfully.',
      type: 'success',
    });
  };

  const handlePrintPDF = () => {
    printDocument();
  };

  const totalAudited = reportData?.summary?.totalAudited ?? 0;
  const hasRecords = totalAudited > 0;

  // Load inspection records for the report selector
const loadInspectionList = async () => {
  try {
    const response = await fetchInspectionsList({
      skip: 0,
      limit: 100,
    });

    setInspectionList(
      Array.isArray(response.data) ? response.data : []
    );
  } catch (error) {
    console.error('Failed to load inspections:', error);
    setReportError('Unable to load inspection records.');
  }
};

// Load the selected inspection report
const handleLoadInspectionReport = async () => {
  if (!selectedInspectionId) return;

  setReportLoading(true);
  setReportError('');
  setInspectionReport(null);

  try {
    const response = await fetchInspectionReport(
      selectedInspectionId
    );

    setInspectionReport(response);
  } catch (error) {
    console.error('Failed to load inspection report:', error);
    setReportError(
      error.message || 'Unable to load inspection report.'
    );
  } finally {
    setReportLoading(false);
  }
};

// Download the backend-generated PDF
const handleDownloadInspectionPDF = async () => {
  if (!selectedInspectionId) return;

  try {
    const pdfBlob = await downloadInspectionReportPDF(
      selectedInspectionId
    );

    const url = window.URL.createObjectURL(pdfBlob);
    const link = document.createElement('a');

    link.href = url;
    link.download = `PCCIS-Inspection-${selectedInspectionId}.pdf`;

    document.body.appendChild(link);
    link.click();
    link.remove();

    window.URL.revokeObjectURL(url);
  } catch (error) {
    console.error('PDF download failed:', error);
    const status =
      error?.status ??
      error?.originalError?.response?.status ??
      error?.response?.status;
    setReportError(
      status === 503
        ? 'Server-side PDF generation is unavailable. Use Print Report to print or save this page.'
        : error.message || 'Unable to download the inspection PDF.'
    );
  }
};

useEffect(() => {
  loadInspectionList();
}, []);

  return (

    <div className="space-y-6">
      {/* Page Header with Export Controls */}
      {/* Individual Inspection Report */}
<div className="bg-white dark:bg-[#19241C] rounded-2xl p-6 border border-[#E5EDE6] dark:border-[#29382D] space-y-4">

  <div>
    <h3 className="text-lg font-bold text-[#17211B] dark:text-[#F0FDF4]">
      Individual Inspection Report
    </h3>
    <p className="text-sm text-[#647067] dark:text-[#A3B3A6] mt-1">
      View a saved inspection report or download its PDF.
    </p>
  </div>

  <div className="flex flex-col sm:flex-row gap-3">

    <select
      value={selectedInspectionId}
      onChange={(e) => {
        setSelectedInspectionId(e.target.value);
        setInspectionReport(null);
        setReportError('');
      }}
      className="flex-1 p-3 rounded-xl border border-[#E5EDE6] dark:border-[#29382D] bg-[#F7FAF7] dark:bg-[#141D17] text-sm"
    >
      <option value="">Select an inspection</option>

      {inspectionList.map((item) => (
        <option key={item.id} value={item.id}>
          {item.inspection_number || `Inspection #${item.id}`}
          {' - '}
          {item.product_name || 'Unnamed product'}
        </option>
      ))}
    </select>

    <button
      onClick={handleLoadInspectionReport}
      disabled={!selectedInspectionId || reportLoading}
      className="px-5 py-3 rounded-xl bg-[#15803D] text-white font-semibold text-sm disabled:opacity-50"
    >
      {reportLoading ? 'Loading...' : 'Load Report'}
    </button>

    <button
      onClick={handleDownloadInspectionPDF}
      disabled={!selectedInspectionId}
      className="px-5 py-3 rounded-xl border border-[#15803D] text-[#15803D] dark:text-[#4ADE80] font-semibold text-sm disabled:opacity-50"
    >
      Download PDF
    </button>

  </div>

  {reportError && (
    <p className="text-sm text-red-600">{reportError}</p>
  )}

  {inspectionReport && (
    <div className="p-4 rounded-xl bg-[#F7FAF7] dark:bg-[#141D17] border border-[#E5EDE6] dark:border-[#29382D]">
      <h4 className="font-bold text-[#17211B] dark:text-[#F0FDF4] mb-2">
        Report Loaded Successfully
      </h4>

      <pre className="text-xs whitespace-pre-wrap break-words text-[#647067] dark:text-[#A3B3A6]">
        {JSON.stringify(inspectionReport, null, 2)}
      </pre>
    </div>
  )}

</div>
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white dark:bg-[#19241C] rounded-2xl p-6 border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)]">
        <div>
          <span className="text-[11px] font-semibold uppercase tracking-wider text-[#15803D] dark:text-[#4ADE80]">
            Regulatory Intelligence
          </span>
          <h2 className="text-xl sm:text-2xl font-bold tracking-tight text-[#17211B] dark:text-[#F0FDF4] font-['Plus_Jakarta_Sans'] mt-0.5">
            Inspection Reports & Analytics
          </h2>
          <p className="text-xs sm:text-sm text-[#647067] dark:text-[#A3B3A6] mt-1">
            Screening activity and saved outcome summaries. These results are not legal determinations.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={handlePrintPDF}
            disabled={!hasRecords}
            className="flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl border border-[#E5EDE6] dark:border-[#29382D] text-[#17211B] dark:text-[#F0FDF4] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26] text-xs font-semibold transition-colors disabled:opacity-40"
          >
            <Printer className="w-3.5 h-3.5 text-[#15803D] dark:text-[#4ADE80]" />
            <span>Print Report</span>
          </button>
          <button
            onClick={handleExportCSV}
            disabled={!hasRecords}
            className="flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#15803D] hover:bg-[#166534] dark:bg-[#22C55E] dark:hover:bg-[#16A34A] text-white dark:text-[#101713] text-xs font-semibold shadow-xs transition-colors disabled:opacity-40"
          >
            <Download className="w-3.5 h-3.5" />
            <span>Export CSV</span>
          </button>
        </div>
      </div>

      {/* Backend Connection Error Banner if Offline */}
      {isOffline && (
        <div className="p-4 rounded-2xl bg-amber-50/70 dark:bg-amber-950/20 border border-amber-500/20 text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-[#17211B] dark:text-[#F0FDF4]">
          <div className="flex items-center gap-3">
            <WifiOff className="w-5 h-5 text-[#D97706] shrink-0" />
            <div>
              <p className="font-semibold text-[#D97706] dark:text-amber-400">Database Connection Offline</p>
              <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6] mt-0.5">
                {errorMessage || 'FastAPI backend is offline. Compliance reports cannot be computed without live data.'}
              </p>
            </div>
          </div>
          <button
            onClick={loadReports}
            className="flex items-center justify-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-white dark:bg-[#19241C] border border-[#E5EDE6] dark:border-[#29382D] text-xs font-semibold text-[#15803D] dark:text-[#4ADE80] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26] shrink-0"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Retry Connection</span>
          </button>
        </div>
      )}

      {/* Reporting Period Filter */}
      <div className="bg-white dark:bg-[#19241C] rounded-2xl p-4 border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)] flex flex-col sm:flex-row items-center justify-between gap-3">
        <div className="flex items-center gap-2 w-full sm:w-auto">
          <Calendar className="w-4 h-4 text-[#15803D] dark:text-[#4ADE80]" />
          <span className="text-xs font-semibold text-[#17211B] dark:text-[#F0FDF4]">
            Reporting Period:
          </span>
          <select
            value={dateRange}
            onChange={(e) => setDateRange(e.target.value)}
            className="text-xs p-1.5 px-2.5 rounded-lg border border-[#E5EDE6] dark:border-[#29382D] bg-[#F7FAF7] dark:bg-[#141D17] text-[#17211B] dark:text-[#F0FDF4] focus:outline-none focus:border-[#15803D]"
          >
            <option value="Last 7 Days">Last 7 Days</option>
            <option value="Last 30 Days">Last 30 Days</option>
            <option value="Current Quarter">Current Quarter</option>
            <option value="Year to Date">Year to Date</option>
          </select>
        </div>
      </div>

      {isLoading ? (
        <div className="py-20 flex flex-col items-center justify-center bg-white dark:bg-[#19241C] rounded-2xl border border-[#E5EDE6] dark:border-[#29382D]">
          <Loader2 className="w-8 h-8 text-[#15803D] dark:text-[#4ADE80] animate-spin mb-3" />
          <p className="text-xs text-[#647067] dark:text-[#A3B3A6] font-medium">
            Aggregating statutory inspection metrics from database...
          </p>
        </div>
      ) : !hasRecords ? (
        /* Empty State */
        <div className="p-12 text-center bg-white dark:bg-[#19241C] rounded-2xl border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)]">
          <div className="w-14 h-14 rounded-2xl bg-[#DCFCE7] dark:bg-[#173D26] text-[#15803D] dark:text-[#4ADE80] flex items-center justify-center mx-auto mb-4">
            <FileText className="w-7 h-7" />
          </div>
          <h3 className="text-base font-bold text-[#17211B] dark:text-[#F0FDF4] font-['Plus_Jakarta_Sans']">
            No inspections yet
          </h3>
          <p className="text-xs text-[#647067] dark:text-[#A3B3A6] mt-1 max-w-sm mx-auto">
            Start your first inspection to see your activity here.
          </p>
          <div className="mt-5">
            <Link
              to="/new-inspection"
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-[#15803D] hover:bg-[#166534] dark:bg-[#22C55E] dark:hover:bg-[#16A34A] text-white dark:text-[#101713] text-xs font-semibold shadow-md shadow-[#15803D]/20 transition-all"
            >
              <PlusCircle className="w-4 h-4" />
              <span>Create First Inspection</span>
            </Link>
          </div>
        </div>
      ) : (
        <>
          {/* Summary KPI Metrics */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
            <StatCard
              title="Total Audited"
              value={totalAudited}
              trend="Actual records"
              trendType="positive"
              icon={FileText}
            />
            <StatCard
              title="Compliance determination"
              value="Not calculated"
              trend="Human review required"
              trendType="neutral"
              icon={Scale}
            />
            <StatCard
              title="Potential Issues"
              value={reportData?.summary?.potentialIssueCount ?? 0}
              trend="Screening flags only"
              trendType="negative"
              icon={AlertTriangle}
            />
            <StatCard
              title="Avg Inspection Time"
              value={reportData?.summary?.avgInspectionTime || 'Not measured'}
              trend="No duration data available"
              trendType="neutral"
              icon={Clock}
            />
            <StatCard
              title="Notices issued"
              value={reportData?.summary?.penaltiesRecommended ?? 'Not recorded'}
              trend="No notice data available"
              trendType="neutral"
              icon={Scale}
            />
          </div>

          {/* Charts Grid */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Trend Area Chart (8 cols) */}
            <div className="lg:col-span-8 bg-white dark:bg-[#19241C] rounded-2xl p-5 border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)]">
              <div className="flex items-center justify-between pb-3 mb-3 border-b border-[#E5EDE6] dark:border-[#29382D]">
                <div>
                  <h3 className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4] font-['Plus_Jakarta_Sans']">
                    Screening Activity
                  </h3>
                  <p className="text-xs text-[#647067] dark:text-[#A3B3A6] mt-0.5">
                    Screenings and potential issues by day
                  </p>
                </div>
                <span className="text-xs font-mono text-[#15803D] dark:text-[#4ADE80] font-semibold">{dateRange}</span>
              </div>
              <ActivityLineChart data={reportData?.trends || []} />
            </div>

            {/* Donut Chart (4 cols) */}
            <div className="lg:col-span-4 bg-white dark:bg-[#19241C] rounded-2xl p-5 border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)]">
              <div className="pb-3 mb-3 border-b border-[#E5EDE6] dark:border-[#29382D]">
                <h3 className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4] font-['Plus_Jakarta_Sans']">
                  Screening Outcomes
                </h3>
                <p className="text-xs text-[#647067] dark:text-[#A3B3A6] mt-0.5">
                  Saved outcomes requiring human interpretation
                </p>
              </div>
              <ComplianceDonutChart data={reportData?.statusBreakdown || []} />
            </div>
          </div>

        </>
      )}
    </div>
  );
}
