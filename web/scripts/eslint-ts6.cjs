/* Loaded with `node --require` by `npm run lint`. typescript-eslint (8.x) uses the classic compiler API
 * (ts.createProgram, ...), which TypeScript 7's package no longer has, so while ESLint runs 'typescript' and
 * 'typescript/*' resolve to @typescript/typescript6. The rest of the project (svelte-check, the build) uses
 * TypeScript 7. Remove this, the package.json override and @typescript/typescript6 once typescript-eslint
 * supports TypeScript 7. */
/** @typedef {{ _resolveFilename: (request: string, ...rest: unknown[]) => string }} Resolver */
const Module = /** @type {Resolver} */ (
	/** @type {unknown} */ (
		// eslint-disable-next-line @typescript-eslint/no-require-imports
		require('node:module')
	)
);

const resolve = Module._resolveFilename;
/** @param {string} request @param {unknown[]} rest */
Module._resolveFilename = function (request, ...rest) {
	if (request === 'typescript' || request.startsWith('typescript/')) {
		request = '@typescript/typescript6' + request.slice('typescript'.length);
	}
	return resolve.call(this, request, ...rest);
};
