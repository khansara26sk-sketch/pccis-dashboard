
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  RotateCcw,
  Upload,
  CheckCircle2,
  AlertCircle,
  FileImage,
  ShieldCheck,
  Clock,
  Image as ImageIcon,
} from 'lucide-react';

import UploadDropzone from '../components/inspection/UploadDropzone';
import {
  createInspection,
  uploadInspectionEvidence,
  fetchInspectionEvidence,
  checkBackendHealth,
} from '../services/inspectionService';
import { useToast } from '../context/ToastContext';

export default function NewInspection() {
  const navigate = useNavigate();
  const { addToast } = useToast();

  const [selectedFile, setSelectedFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);

  const [inspectionDraft, setInspectionDraft] = useState(null);
  const [evidenceData, setEvidenceData] = useState(null);

  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(null);
  const [apiError, setApiError] = useState(null);
  const [maxUploadSizeMb, setMaxUploadSizeMb] = useState(null);
  const [uploadOutcomeUnknown, setUploadOutcomeUnknown] = useState(false);
  const [uploadFingerprint, setUploadFingerprint] = useState(null);
  const [isReconcilingUpload, setIsReconcilingUpload] = useState(false);
  const [draftCreationUnknown, setDraftCreationUnknown] = useState(false);
  const [productName, setProductName] = useState('');

  useEffect(() => {
    let active = true;
    checkBackendHealth().then((health) => {
      if (active && Number.isFinite(health.maxUploadSizeMb)) {
        setMaxUploadSizeMb(health.maxUploadSizeMb);
      }
    });
    return () => {
      active = false;
    };
  }, []);

  // Clean up preview URLs when the selected image changes or page unmounts.
  useEffect(() => {
    return () => {
      if (previewUrl) {
        URL.revokeObjectURL(previewUrl);
      }
    };
  }, [previewUrl]);

  const handleFileSelect = (file) => {
    if (!file || uploadOutcomeUnknown || draftCreationUnknown) return;

    setSelectedFile(file);
    setPreviewUrl(URL.createObjectURL(file));
    setEvidenceData(null);
    setApiError(null);
    setUploadProgress(null);
    setUploadOutcomeUnknown(false);
    setUploadFingerprint(null);
  };

  const handleClear = () => {
    if (uploadOutcomeUnknown || draftCreationUnknown) return;
    setSelectedFile(null);
    setPreviewUrl(null);
    setEvidenceData(null);
    setApiError(null);
    setUploadProgress(null);
    setUploadOutcomeUnknown(false);
    setUploadFingerprint(null);

    // Keep an already-created draft so another image can use it.
  };

  const handleStartUpload = async () => {
    if (!selectedFile || isUploading || uploadOutcomeUnknown) return;

    setIsUploading(true);
    setApiError(null);
    setUploadProgress(0);
    let draftForUpload = inspectionDraft;
    let fileSha256 = null;

    try {
      if (globalThis.crypto?.subtle) {
        const digest = await globalThis.crypto.subtle.digest(
          'SHA-256',
          await selectedFile.arrayBuffer()
        );
        fileSha256 = Array.from(new Uint8Array(digest))
          .map((byte) => byte.toString(16).padStart(2, '0'))
          .join('');
      }

      // Create a database inspection draft only once.
      if (!draftForUpload) {
        const draftResponse = await createInspection(productName.trim() || null);
        draftForUpload = draftResponse.data;
        setInspectionDraft(draftForUpload);
      }

      // Upload the selected image against the real inspection ID.
      const uploadResponse = await uploadInspectionEvidence(
        draftForUpload.id,
        selectedFile,
        (progress) => {
          setUploadProgress(progress);
        }
      );

      setEvidenceData(uploadResponse.data);
      setUploadOutcomeUnknown(false);
      setUploadFingerprint(null);

      addToast({
        title: 'Image Uploaded Successfully',
        message: `Evidence has been saved for inspection ${draftForUpload.inspection_number}.`,
        type: 'success',
      });
    } catch (err) {
      console.error('Inspection upload error:', err);

      const requestMayHaveCompleted =
        err?.isNetworkError ||
        err?.originalError?.code === 'ECONNABORTED' ||
        err?.originalError?.code === 'ETIMEDOUT';

      if (requestMayHaveCompleted && !draftForUpload) {
        setDraftCreationUnknown(true);
        setApiError(
          'Inspection creation timed out and its outcome is unknown. Check Inspection History before attempting another inspection.'
        );
        return;
      }

      if (requestMayHaveCompleted && draftForUpload) {
        setInspectionDraft(draftForUpload);
        setUploadOutcomeUnknown(true);
      }

      if (requestMayHaveCompleted && draftForUpload && fileSha256) {
        setUploadFingerprint(fileSha256);
        setApiError(
          'The upload response timed out. Checking saved evidence before allowing another upload.'
        );
        try {
          const response = await fetchInspectionEvidence(draftForUpload.id);
          const items = Array.isArray(response.data) ? response.data : [];
          const matchingEvidence = items.find(
            (item) => item.sha256 === fileSha256
          );
          if (matchingEvidence) {
            setEvidenceData(matchingEvidence);
            setUploadOutcomeUnknown(false);
            setUploadFingerprint(null);
            setApiError(null);
            addToast({
              title: 'Upload Confirmed',
              message: 'The saved evidence was found after the upload timed out.',
              type: 'success',
            });
            return;
          }
          setApiError(
            'The upload status is not yet confirmed. Check for saved evidence before retrying.'
          );
        } catch {
          setApiError(
            'The upload status could not be checked. Do not retry until evidence status can be confirmed.'
          );
        }
        return;
      }

      if (requestMayHaveCompleted && draftForUpload) {
        setApiError(
          'The upload outcome could not be reconciled safely. Check Inspection History before trying again.'
        );
        return;
      }

      const errorMessage =
        err.message ||
        'The inspection could not be created or the image could not be uploaded.';

      setApiError(errorMessage);

      addToast({
        title: 'Upload Failed',
        message: errorMessage,
        type: 'error',
      });
    } finally {
      setIsUploading(false);
    }
  };

  const handleCheckUploadStatus = async () => {
    if (!inspectionDraft || !uploadFingerprint || isReconcilingUpload) return;

    setIsReconcilingUpload(true);
    try {
      const response = await fetchInspectionEvidence(inspectionDraft.id);
      const items = Array.isArray(response.data) ? response.data : [];
      const matchingEvidence = items.find(
        (item) => item.sha256 === uploadFingerprint
      );

      if (matchingEvidence) {
        setEvidenceData(matchingEvidence);
        setUploadOutcomeUnknown(false);
        setUploadFingerprint(null);
        setApiError(null);
        addToast({
          title: 'Upload Confirmed',
          message: 'The saved evidence was found.',
          type: 'success',
        });
      } else {
        setUploadOutcomeUnknown(false);
        setUploadFingerprint(null);
        setApiError(
          'No matching saved evidence was found. The upload can now be retried.'
        );
      }
    } catch (err) {
      setApiError(
        err.message || 'Evidence status could not be checked. Do not retry yet.'
      );
    } finally {
      setIsReconcilingUpload(false);
    }
  };

  const handleReset = () => {
    if (uploadOutcomeUnknown || draftCreationUnknown) return;
    setSelectedFile(null);
    setPreviewUrl(null);
    setInspectionDraft(null);
    setEvidenceData(null);
    setApiError(null);
    setUploadProgress(null);
    setUploadOutcomeUnknown(false);
    setUploadFingerprint(null);
    setProductName('');
    setDraftCreationUnknown(false);
  };

  const formatFileSize = (bytes) => {
    if (bytes === null || bytes === undefined) return 'Not available';

    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) {
      return `${(bytes / 1024).toFixed(2)} KB`;
    }

    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  };

  const preprocessingStatus =
    evidenceData?.preprocessing_status || 'Pending';

  const isPreprocessingComplete =
    String(preprocessingStatus).toLowerCase() === 'completed';
  const canViewOcrResults =
    Number.isSafeInteger(evidenceData?.inspection_id) &&
    evidenceData.inspection_id > 0 &&
    Number.isSafeInteger(evidenceData?.id) &&
    evidenceData.id > 0;

  return (
    <div className="space-y-6">

      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white dark:bg-[#19241C] rounded-2xl p-6 border border-[#E5EDE6] dark:border-[#29382D] shadow-[0_2px_8px_rgba(21,128,61,0.03)]">

        <div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-[#15803D] dark:text-[#4ADE80]">
              Inspection Management
            </span>
          </div>

          <h2 className="text-xl sm:text-2xl font-bold tracking-tight text-[#17211B] dark:text-[#F0FDF4] mt-1">
            Packaged Commodity Label Inspection
          </h2>

          <p className="text-xs sm:text-sm text-[#647067] dark:text-[#A3B3A6] mt-1">
            Upload a package label image and save it as inspection evidence.
          </p>
        </div>

        {(inspectionDraft || selectedFile) && (
          <button
            type="button"
            onClick={handleReset}
            disabled={isUploading || uploadOutcomeUnknown || draftCreationUnknown}
            className="flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-semibold text-[#647067] dark:text-[#A3B3A6] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26] border border-[#E5EDE6] dark:border-[#29382D] transition-colors disabled:opacity-50"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            Reset
          </button>
        )}
      </div>

      {/* API Error */}
      {apiError && (
        <div className="p-4 rounded-2xl border border-red-500/20 bg-red-50/70 dark:bg-red-950/20 text-xs text-red-600 dark:text-red-400 flex items-start gap-3">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />

          <div className="flex-1">
            <p className="font-semibold text-sm mb-1">
              Inspection Processing Error
            </p>

            <p>{apiError}</p>

            <p className="mt-2 text-xs">
              {uploadOutcomeUnknown || draftCreationUnknown
                ? 'Do not retry while the request outcome is unknown.'
                : 'Check that the backend is running and that you are logged in. You can retry after resolving the issue.'}
            </p>
          </div>
        </div>
      )}

      {/* Existing Draft Information */}
      {inspectionDraft && (
        <div className="bg-white dark:bg-[#19241C] rounded-2xl border border-[#E5EDE6] dark:border-[#29382D] p-5">
          <div className="flex items-center gap-3">
            <div className="p-2.5 rounded-xl bg-[#DCFCE7] dark:bg-[#173D26] text-[#15803D] dark:text-[#4ADE80]">
              <ShieldCheck className="w-5 h-5" />
            </div>

            <div>
              <p className="text-xs text-[#647067] dark:text-[#A3B3A6]">
                Database Inspection Draft
              </p>

              <p className="text-sm font-bold text-[#17211B] dark:text-[#F0FDF4]">
                {inspectionDraft.inspection_number}
              </p>
            </div>

            <span className="ml-auto text-[10px] font-semibold px-2.5 py-1 rounded-full bg-[#FEF3C7] text-[#92400E]">
              {inspectionDraft.status}
            </span>
          </div>
        </div>
      )}

      {/* Image Upload */}
      {!evidenceData && (
        <div className="space-y-4">

          <UploadDropzone
            file={selectedFile}
            previewUrl={previewUrl}
            onFileSelect={handleFileSelect}
            onClear={handleClear}
            uploadProgress={isUploading ? uploadProgress : null}
            maxFileSizeMb={maxUploadSizeMb}
            onInvalid={(message) => setApiError(message)}
            disabled={uploadOutcomeUnknown || draftCreationUnknown}
          />

          <label className="block rounded-xl border border-[#E5EDE6] dark:border-[#29382D] bg-white dark:bg-[#19241C] p-4">
            <span className="block text-xs font-semibold text-[#17211B] dark:text-[#F0FDF4] mb-2">
              Product name (optional)
            </span>
            <input
              type="text"
              maxLength={255}
              value={productName}
              onChange={(event) => setProductName(event.target.value)}
              disabled={Boolean(inspectionDraft) || isUploading || draftCreationUnknown}
              placeholder="Enter the product name"
              className="w-full rounded-lg border border-[#E5EDE6] dark:border-[#29382D] bg-[#F7FAF7] dark:bg-[#141D17] px-3 py-2 text-sm text-[#17211B] dark:text-[#F0FDF4] disabled:opacity-60"
            />
          </label>

          {uploadOutcomeUnknown && (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-50 p-4 text-xs text-amber-900 dark:bg-amber-950/20 dark:text-amber-200">
              <span>Upload status is unknown; another upload is blocked until checked.</span>
              {uploadFingerprint ? (
                <button
                  type="button"
                  onClick={handleCheckUploadStatus}
                  disabled={isReconcilingUpload}
                  className="shrink-0 rounded-lg border border-amber-600/30 px-3 py-2 font-semibold disabled:opacity-50"
                >
                  {isReconcilingUpload ? 'Checking…' : 'Check status'}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => navigate('/history')}
                  className="shrink-0 rounded-lg border border-amber-600/30 px-3 py-2 font-semibold"
                >
                  View history
                </button>
              )}
            </div>
          )}

          {draftCreationUnknown && (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-50 p-4 text-xs text-amber-900 dark:bg-amber-950/20 dark:text-amber-200">
              <span>Inspection creation is unconfirmed. Do not create another until history is checked.</span>
              <button
                type="button"
                onClick={() => navigate('/history')}
                className="shrink-0 rounded-lg border border-amber-600/30 px-3 py-2 font-semibold"
              >
                View history
              </button>
            </div>
          )}

          {selectedFile && (
            <div className="flex justify-end pt-2">
              <button
                type="button"
                onClick={handleStartUpload}
                disabled={isUploading || uploadOutcomeUnknown || draftCreationUnknown}
                className="flex items-center gap-2 px-6 py-3 rounded-xl bg-[#15803D] hover:bg-[#166534] dark:bg-[#22C55E] dark:hover:bg-[#16A34A] text-white dark:text-[#101713] font-semibold text-sm shadow-md shadow-[#15803D]/20 transition-all disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {isUploading ? (
                  <>
                    <Clock className="w-4 h-4 animate-spin" />
                    <span>
                      {uploadProgress === 100
                        ? 'Processing image...'
                        : 'Uploading image...'}
                    </span>
                  </>
                ) : (
                  <>
                    <Upload className="w-4 h-4" />
                    <span>
                      {inspectionDraft
                        ? 'Upload Evidence'
                        : 'Create Inspection & Upload'}
                    </span>
                  </>
                )}
              </button>
            </div>
          )}

          {isUploading && (
            <div className="bg-white dark:bg-[#19241C] rounded-xl border border-[#E5EDE6] dark:border-[#29382D] p-4">
              <div className="flex justify-between items-center mb-2">
                <span className="text-xs font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  Image Upload Progress
                </span>

                <span className="text-xs font-bold text-[#15803D] dark:text-[#4ADE80]">
                  {uploadProgress ?? 0}%
                </span>
              </div>

              <div className="h-2 rounded-full bg-[#E5EDE6] dark:bg-[#29382D] overflow-hidden">
                <div
                  className="h-full bg-[#15803D] dark:bg-[#22C55E] rounded-full transition-all duration-200"
                  style={{ width: `${uploadProgress ?? 0}%` }}
                />
              </div>

              <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6] mt-2">
                The server is receiving your image. Image preprocessing
                information will appear after the upload response.
              </p>
            </div>
          )}
        </div>
      )}

      {/* Actual Upload Result */}
      {evidenceData && (
        <div className="space-y-5">

          <div className="bg-white dark:bg-[#19241C] rounded-2xl border border-[#BBF7D0] dark:border-[#245B35] p-5">

            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-[#DCFCE7] dark:bg-[#173D26] text-[#15803D] dark:text-[#4ADE80]">
                <CheckCircle2 className="w-6 h-6" />
              </div>

              <div>
                <h3 className="text-base font-bold text-[#17211B] dark:text-[#F0FDF4]">
                  Evidence Uploaded Successfully
                </h3>

                <p className="text-xs text-[#647067] dark:text-[#A3B3A6] mt-1">
                  The image and its metadata have been saved by the backend.
                </p>
              </div>
            </div>
          </div>

          {/* Evidence Details */}
          <div className="bg-white dark:bg-[#19241C] rounded-2xl border border-[#E5EDE6] dark:border-[#29382D] p-5 space-y-4">

            <div className="flex items-center gap-2">
              <FileImage className="w-5 h-5 text-[#15803D] dark:text-[#4ADE80]" />

              <h3 className="font-bold text-sm text-[#17211B] dark:text-[#F0FDF4]">
                Uploaded Evidence Details
              </h3>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Evidence ID
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {evidenceData.id}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Inspection ID
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {evidenceData.inspection_id}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Original Filename
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4] break-all">
                  {evidenceData.original_filename}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  File Type
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {evidenceData.content_type}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  File Size
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {formatFileSize(evidenceData.file_size_bytes)}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Original Image Dimensions
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {evidenceData.width && evidenceData.height
                    ? `${evidenceData.width} × ${evidenceData.height}`
                    : 'Not available'}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Preprocessing Status
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {preprocessingStatus}
                </p>
              </div>

              <div>
                <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6]">
                  Processed Image Dimensions
                </p>
                <p className="text-sm font-semibold text-[#17211B] dark:text-[#F0FDF4]">
                  {evidenceData.processed_width && evidenceData.processed_height
                    ? `${evidenceData.processed_width} × ${evidenceData.processed_height}`
                    : 'Not available'}
                </p>
              </div>
            </div>

            {evidenceData.preprocessing_error && (
              <div className="p-3 rounded-xl bg-red-50 dark:bg-red-950/20 text-xs text-red-600 dark:text-red-400">
                {evidenceData.preprocessing_error}
              </div>
            )}
          </div>

          {/* Uploaded Image Preview */}
          <div className="bg-white dark:bg-[#19241C] rounded-2xl border border-[#E5EDE6] dark:border-[#29382D] p-5">

            <div className="flex items-center gap-2 mb-4">
              <ImageIcon className="w-5 h-5 text-[#15803D] dark:text-[#4ADE80]" />

              <h3 className="font-bold text-sm text-[#17211B] dark:text-[#F0FDF4]">
                Uploaded Package Image
              </h3>
            </div>

            {previewUrl && (
              <img
                src={previewUrl}
                alt="Uploaded package label"
                className="max-h-[420px] max-w-full mx-auto rounded-xl object-contain border border-[#E5EDE6] dark:border-[#29382D]"
              />
            )}
          </div>

          {/* Processing Scope */}
          <div className="bg-[#F0FDF4] dark:bg-[#173D26]/40 border border-[#BBF7D0] dark:border-[#245B35] rounded-2xl p-5">
            <h3 className="text-sm font-bold text-[#166534] dark:text-[#4ADE80]">
              Current Backend Processing
            </h3>

            <ul className="mt-3 space-y-2 text-xs text-[#365B40] dark:text-[#C5E8CE]">
              <li className="flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                Inspection draft saved in database
              </li>

              <li className="flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                Original image uploaded and evidence metadata saved
              </li>

              <li className="flex items-center gap-2">
                {isPreprocessingComplete ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                ) : (
                  <Clock className="w-4 h-4 shrink-0" />
                )}
                Image preprocessing: {preprocessingStatus}
              </li>
            </ul>

            <p className="text-[11px] text-[#647067] dark:text-[#A3B3A6] mt-4">
              Review extracted text and confidence in OCR Results. Automatic
              compliance verification and officer review submission are not
              connected yet.
            </p>
          </div>

          <div className="flex flex-wrap justify-end gap-3">
            <button
              type="button"
              onClick={handleReset}
              className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-[#E5EDE6] dark:border-[#29382D] text-xs font-semibold text-[#17211B] dark:text-[#F0FDF4] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26]"
            >
              <RotateCcw className="w-4 h-4" />
              New Inspection
            </button>

            <button
              type="button"
              onClick={handleClear}
              className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-[#E5EDE6] dark:border-[#29382D] text-xs font-semibold text-[#15803D] dark:text-[#4ADE80] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26]"
            >
              Upload another image to this inspection
            </button>

            <button
              type="button"
              onClick={() => navigate('/history')}
              className="flex items-center gap-2 px-5 py-2.5 rounded-xl bg-[#15803D] hover:bg-[#166534] dark:bg-[#22C55E] text-white dark:text-[#101713] text-xs font-semibold"
            >
              View Inspection History
            </button>

            {canViewOcrResults ? (
              <button
                type="button"
                onClick={() => {
                  const params = new URLSearchParams({
                    inspectionId: String(evidenceData.inspection_id),
                    evidenceId: String(evidenceData.id),
                  });
                  navigate(`/ocr-results?${params.toString()}`);
                }}
                className="flex items-center gap-2 px-4 py-2.5 rounded-xl border border-[#E5EDE6] dark:border-[#29382D] text-xs font-semibold text-[#15803D] dark:text-[#4ADE80] hover:bg-[#F0FDF4] dark:hover:bg-[#173D26]"
              >
                View OCR Results
              </button>
            ) : (
              <p className="self-center text-xs text-[#DC2626] dark:text-red-400">
                OCR results are unavailable because the upload response did not
                include valid evidence identifiers.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
