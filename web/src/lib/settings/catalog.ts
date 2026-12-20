/** Settings catalog types and pure helpers (issue #22). Values are kept in Orca's JSON form: string, or string[] for vector options. */

export type Level = 'basic' | 'advanced' | 'expert';
export type Scope = 'process' | 'filament' | 'machine';
export type Raw = string | string[];
export type Values = Record<string, Raw>;

export type CatalogEntry = {
	key: string;
	label: string;
	tooltip: string;
	category: string;
	group: string;
	type: 'bool' | 'int' | 'float' | 'percent' | 'string' | 'enum' | 'list';
	vector: boolean;
	scope: Scope;
	level: Level;
	ui: boolean;
	enum?: { value: string; label: string }[];
	editable?: boolean;
	min?: number;
	max?: number;
	unit?: string;
	default?: string | number | boolean;
	multiline?: boolean;
	readonly?: boolean;
};
export type Catalog = {
	source?: { sha?: string };
	levels: Level[];
	settings: Record<string, CatalogEntry>;
};

export const LEVELS: { value: Level; label: string }[] = [
	{ value: 'basic', label: 'Basic' },
	{ value: 'advanced', label: 'Advanced' },
	{ value: 'expert', label: 'Expert' }
];
export const SCOPES: { value: Scope; label: string }[] = [
	{ value: 'process', label: 'Process' },
	{ value: 'filament', label: 'Filament' },
	{ value: 'machine', label: 'Machine' }
];
const RANK: Record<Level, number> = { basic: 0, advanced: 1, expert: 2 };
export const levelAllows = (shown: Level, entry: Level) => RANK[entry] <= RANK[shown];

const first = (v: Raw | undefined) => (Array.isArray(v) ? (v[0] ?? '') : (v ?? ''));
/** True when the control edits a percent that is always a percentage (the '%' is implied by the unit). */
const pctOnly = (e: CatalogEntry) => e.type === 'percent' && !(e.unit ?? '').includes('mm');

/** Text shown in the control for a value. */
export function toText(e: CatalogEntry, v: Raw | undefined): string {
	if (v === undefined) return '';
	if (Array.isArray(v) && (v.length !== 1 || e.type === 'list'))
		return v.join(e.multiline ? '\n' : ', ');
	let t = first(v);
	if (pctOnly(e) && t.endsWith('%')) t = t.slice(0, -1);
	return t;
}

/** Value for the text typed into a control. */
export function fromText(e: CatalogEntry, text: string, prev: Raw | undefined): Raw {
	const t = text.trim();
	const multi = e.vector && (e.type === 'list' || (Array.isArray(prev) && prev.length > 1));
	if (multi)
		return text
			.split(e.multiline ? '\n' : ',')
			.map((s) => s.trim())
			.filter(Boolean);
	const out = pctOnly(e) && t !== '' && !t.endsWith('%') ? `${t}%` : t;
	return e.vector ? [out] : out;
}

export const isTrue = (v: Raw | undefined) => ['1', 'true'].includes(first(v).toLowerCase());
export const boolValue = (e: CatalogEntry, on: boolean): Raw =>
	e.vector ? [on ? '1' : '0'] : on ? '1' : '0';

const num = (s: string) =>
	s.trim() === '' || Number.isNaN(Number(s.replace('%', ''))) ? null : Number(s.replace('%', ''));
function eqOne(a: string, b: string) {
	if (a === b) return true;
	const na = num(a);
	const nb = num(b);
	return na !== null && nb !== null && na === nb && a.endsWith('%') === b.endsWith('%');
}
/** Orca-form equality ("0.20" equals "0.2", "15%" equals "15%"). */
export function sameValue(a: Raw | undefined, b: Raw | undefined): boolean {
	if (a === undefined || b === undefined) return a === b;
	const x = Array.isArray(a) ? a : [a];
	const y = Array.isArray(b) ? b : [b];
	return x.length === y.length && x.every((v, i) => eqOne(v, y[i]));
}

/** Client-side check of what the user typed; the server re-validates (catalog + validate.py rules). */
export function checkText(e: CatalogEntry, text: string): string | null {
	if (!['int', 'float', 'percent'].includes(e.type) || text.trim() === '') return null;
	const t = text.trim();
	const n = num(t);
	if (n === null) return 'Enter a number';
	if (e.type === 'int' && !Number.isInteger(n)) return 'Enter a whole number';
	const mixed = (e.unit ?? '').includes('mm') && t.endsWith('%');
	if (!mixed && e.min !== undefined && n < e.min) return `Minimum is ${e.min}`;
	if (!mixed && e.max !== undefined && n > e.max) return `Maximum is ${e.max}`;
	return null;
}

export type Filter = { scope: Scope; level: Level; query: string; modified: Set<string> };

/** Catalog entries visible in the panel for a filter: UI-visible keys of the scope; modified keys always show; search ignores the level. */
export function filterEntries(cat: Catalog, f: Filter): CatalogEntry[] {
	const q = f.query.trim().toLowerCase();
	return Object.values(cat.settings).filter((e) => {
		if (!e.ui || e.scope !== f.scope) return false;
		if (q) {
			return [e.label, e.key, e.tooltip, e.group, e.category].some((s) =>
				s.toLowerCase().includes(q)
			);
		}
		return f.modified.has(e.key) || levelAllows(f.level, e.level);
	});
}

export type TreeNodeData = { id: string; label: string; badge?: number; children?: TreeNodeData[] };

/** Category -> group tree with counts, plus the "All" and "Modified" entries. */
export function buildTree(entries: CatalogEntry[], modified: Set<string>): TreeNodeData[] {
	const cats = new Map<string, Map<string, number>>();
	for (const e of entries) {
		const g = cats.get(e.category) ?? new Map<string, number>();
		g.set(e.group, (g.get(e.group) ?? 0) + 1);
		cats.set(e.category, g);
	}
	const nodes: TreeNodeData[] = [
		{ id: 'all', label: 'All settings', badge: entries.length },
		{ id: 'modified', label: 'Modified', badge: entries.filter((e) => modified.has(e.key)).length }
	];
	for (const [c, groups] of cats) {
		nodes.push({
			id: `c:${c}`,
			label: c,
			badge: [...groups.values()].reduce((a, b) => a + b, 0),
			children: [...groups].map(([g, n]) => ({ id: `g:${c}/${g}`, label: g, badge: n }))
		});
	}
	return nodes;
}

export function inNode(e: CatalogEntry, node: string, modified: Set<string>): boolean {
	if (node === 'all') return true;
	if (node === 'modified') return modified.has(e.key);
	if (node.startsWith('c:')) return e.category === node.slice(2);
	return `${e.category}/${e.group}` === node.slice(2);
}

/** Group entries (already ordered as in Orca's tabs) for display under headings. */
export function groupEntries(entries: CatalogEntry[]): { title: string; items: CatalogEntry[] }[] {
	const out: { title: string; items: CatalogEntry[] }[] = [];
	for (const e of entries) {
		const title = `${e.category} / ${e.group}`;
		let g = out.find((x) => x.title === title);
		if (!g) out.push((g = { title, items: [] }));
		g.items.push(e);
	}
	return out;
}
