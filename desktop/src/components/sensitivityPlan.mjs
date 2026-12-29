export function parseSensitivityValues(kind, raw, choices = []) {
  const tokens = String(raw ?? "").split(",").map(value => value.trim()).filter(Boolean);
  if (!tokens.length) throw new Error("Enter at least one candidate value.");
  if (tokens.length > 100) throw new Error("A row cannot contain more than 100 values.");
  if (kind === "int") return tokens.map(token => {
    if (!/^-?\d+$/.test(token)) throw new Error(\`"\${token}" is not an integer.\`);
    const value = Number(token);
    if (!Number.isSafeInteger(value)) throw new Error(\`"\${token}" is outside the safe integer range.\`);
    return value;
  });
  if (kind === "float") return tokens.map(token => {
    if (!Number.isFinite(Number(token))) throw new Error(\`"\${token}" is not a finite number.\`);
    return Number(token);
  });
  if (kind === "bool") return tokens.map(token => {
    if (token.toLowerCase() === "true") return true;
    if (token.toLowerCase() === "false") return false;
    throw new Error(\`"\${token}" must be true or false.\`);
  });
  if (kind === "choice") return tokens.map(token => {
    const match = choices.find(choice => String(choice) === token);
    if (match === undefined) throw new Error(\`"\${token}" is not a declared choice.\`);
    return match;
  });
  return tokens;
}
export function formatSensitivityValues(values) {
  return (values ?? []).map(value => String(value)).join(", ");
}
export function buildSensitivityValidationPayload({ catalogue, selectedAlgorithms, rows, nRuns, seed }) {
  if (!catalogue || catalogue.contract_version !== 1 || typeof catalogue.catalogue_revision !== "string") {
    throw new Error("The sensitivity catalogue is unavailable or unsupported.");
  }
  const parsedRuns = Number(nRuns);
  const parsedSeed = Number(seed);
  if (!Number.isInteger(parsedRuns) || parsedRuns < 1 || parsedRuns > 50) {
    throw new Error("Runs per point must be an integer from 1 to 50.");
  }
  if (!Number.isInteger(parsedSeed) || parsedSeed < 0 || parsedSeed > 2147483647) {
    throw new Error("Seed must be an integer from 0 to 2147483647.");
  }
  const parameters = new Map((catalogue.parameters ?? []).map(item => [item.key, item]));
  return {
    contract_version: catalogue.contract_version,
    catalogue_revision: catalogue.catalogue_revision,
    selected_algorithms: [...selectedAlgorithms],
    rows: rows.map(row => {
      const parameter = parameters.get(row.parameter);
      if (!parameter) throw new Error(\`Unknown parameter: \${row.parameter}\`);
      return {
        row_id: row.row_id,
        parameter: row.parameter,
        algorithm: parameter.algorithm ?? selectedAlgorithms[0] ?? "",
        enabled: row.enabled,
        values: row.enabled
          ? parseSensitivityValues(parameter.kind, row.valuesText, parameter.choices ?? [])
          : [],
      };
    }),
    n_runs: parsedRuns,
    experiment_seed: parsedSeed,
  };
}
