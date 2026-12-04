export const mapReportProductFields = (extractedFields, humanizeFieldName) =>
  extractedFields.map((field) => ({
    id: field?.id,
    label: `${humanizeFieldName(field?.field_name)}${
      field?.manually_corrected ? ' (corrected)' : ''
    }`,
    value:
      typeof field?.extracted_value === 'string' &&
      field.extracted_value.trim()
        ? field.extracted_value
        : null,
    status: field?.status,
    ...(typeof field?.confidence === 'number' &&
    Number.isFinite(field.confidence)
      ? { confidence: field.confidence }
      : {}),
  }));
