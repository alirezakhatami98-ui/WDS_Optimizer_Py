import type { OptimizationRunResult } from "../state/AppState";

export type ResultFilterField = "run" | "algorithm" | "status" | "seed" | "feasible";
export type ResultFilterClause = { field: ResultFilterField; values: string[] };
export type ParsedResultFilter = { clauses: ResultFilterClause[]; terms: string[]; error: string | null };

const FIELDS: ResultFilterField[] = ["run", "algorithm", "status", "seed", "feasible"];

export function parseResultFilter(source: string): ParsedResultFilter {
  const clauses: ResultFilterClause[] = [];
  const terms: string[] = [];
  // Spaces after commas are accepted, while whitespace still separates clauses.
  const tokens = source.trim().replace(/:\s+/g, ":").replace(/,\s+/g, ",").split(/\s+/).filter(Boolean);
  for (const token of tokens) {
    const colon = token.indexOf(":");
    if (colon < 0) { terms.push(token.toLocaleLowerCase()); continue; }
    const field = token.slice(0, colon).toLocaleLowerCase() as ResultFilterField;
    const raw = token.slice(colon + 1);
    if (!FIELDS.includes(field)) return { clauses, terms, error: `Unknown filter field "${token.slice(0, colon)}". Use run, algorithm, status, seed, or feasible.` };
    if (!raw) return { clauses, terms, error: `Add a value after "${field}:".` };
    const values = raw.split(",").map(value => value.trim()).filter(Boolean);
    if (!values.length) return { clauses, terms, error: `Add at least one value for "${field}:".` };
    if ((field === "run" || field === "seed") && values.some(value => !/^\d+$/.test(value)))
      return { clauses, terms, error: `Values for "${field}:" must be whole numbers.` };
    if (field === "feasible" && values.some(value => !["true", "false"].includes(value.toLowerCase())))
      return { clauses, terms, error: 'Values for "feasible:" must be true or false.' };
    clauses.push({ field, values: values.map(value => value.toLocaleLowerCase()) });
  }
  return { clauses, terms, error: null };
}

export function matchesResultFilter(run: OptimizationRunResult, parsed: ParsedResultFilter): boolean {
  if (parsed.error) return false;
  const haystack = [run.algorithm, String(run.run_index), String(run.seed), run.status,
    run.error, run.cost === null ? "" : String(run.cost), run.feasible === null ? "" : String(run.feasible)]
    .join(" ").toLocaleLowerCase();
  if (!parsed.terms.every(term => haystack.includes(term))) return false;
  return parsed.clauses.every(({ field, values }) => {
    const candidates: Record<ResultFilterField, string> = {
      run: String(run.run_index), algorithm: run.algorithm.toLocaleLowerCase(),
      status: run.status.toLocaleLowerCase(), seed: String(run.seed),
      feasible: run.feasible === null ? "unavailable" : String(run.feasible),
    };
    return values.includes(candidates[field]);
  });
}

export function resultFilterSuggestions(source: string, runs: OptimizationRunResult[]): Array<{ label: string; insert: string; detail: string }> {
  const fragment = source.slice(source.lastIndexOf(" ") + 1);
  const colon = fragment.indexOf(":");
  if (colon < 0) {
    const prefix = fragment.toLocaleLowerCase();
    return FIELDS.filter(field => field.startsWith(prefix)).map(field => ({
      label: field + ":", insert: field + ":", detail: "Filter field",
    }));
  }
  const field = fragment.slice(0, colon).toLocaleLowerCase() as ResultFilterField;
  if (!FIELDS.includes(field)) return [];
  const valuePart = fragment.slice(colon + 1);
  const parts = valuePart.split(",");
  const prefix = (parts[parts.length - 1] ?? "").toLocaleLowerCase();
  const values = field === "run" ? runs.map(run => String(run.run_index))
    : field === "seed" ? runs.map(run => String(run.seed))
    : field === "algorithm" ? runs.map(run => run.algorithm)
    : field === "status" ? runs.map(run => run.status)
    : ["true", "false"];
  return [...new Set(values)].filter(value => value.toLocaleLowerCase().startsWith(prefix)).slice(0, 12).map(value => ({
    label: value,
    insert: fragment.slice(0, colon + 1) + parts.slice(0, -1).join(",") + (parts.length > 1 ? "," : "") + value,
    detail: field,
  }));
}
