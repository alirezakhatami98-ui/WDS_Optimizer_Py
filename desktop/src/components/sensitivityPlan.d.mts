export type SensitivityValue = string | number | boolean;
export function parseSensitivityValues(kind: string, raw: unknown, choices?: SensitivityValue[]): SensitivityValue[];
export function formatSensitivityValues(values: SensitivityValue[] | undefined): string;
export function buildSensitivityValidationPayload(args: {
  catalogue: {
    contract_version: number;
    catalogue_revision: string;
    parameters: Array<{ key: string; kind: string; algorithm: string | null; choices?: SensitivityValue[] }>;
  };
  selectedAlgorithms: string[];
  rows: Array<{ row_id: string; parameter: string; enabled: boolean; valuesText: string }>;
  nRuns: string;
  seed: string;
}): {
  contract_version: number;
  catalogue_revision: string;
  selected_algorithms: string[];
  rows: Array<{ row_id: string; parameter: string; algorithm: string; enabled: boolean; values: SensitivityValue[] }>;
  n_runs: number;
  experiment_seed: number;
};
