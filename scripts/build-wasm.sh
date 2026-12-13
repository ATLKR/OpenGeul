#!/usr/bin/env bash
# Rebuild the same patched parser used by the native application, on a standard runner.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
export RUSTUP_TOOLCHAIN=1.93.1
export CARGO_TARGET_DIR="$root/.work/target-wasm"
export WASM_PACK_CACHE="$root/.work/tooling/wasm-pack-cache"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --target wasm32-unknown-unknown
cargo test --manifest-path overlay/namespace-tests/Cargo.toml
cargo test --locked --manifest-path overlay/store-update-tests/Cargo.toml
node --experimental-strip-types --test tests/composition-final.test.mjs
python scripts/prepare_upstream.py --fetch-only
python e2e/check_namespaces.py .work/hop .work/hop/apps/studio-host/vendor/rhwp-core .work/namespace-red --red
node e2e/table_height.mjs generate .work/hop/apps/studio-host/vendor/rhwp-core .work/table-fixtures
python e2e/table_height_fixtures.py .work/table-fixtures
node e2e/table_height.mjs verify .work/hop/apps/studio-host/vendor/rhwp-core .work/table-fixtures
export COREPACK_HOME="$root/.work/tooling/corepack"
mkdir -p "$root/.work/tooling/bin"
corepack enable --install-directory "$root/.work/tooling/bin"
export PATH="$root/.work/tooling/bin:$PATH"
(cd .work/hop && pnpm install --frozen-lockfile)
python scripts/font_test_contract.py .work/hop
python scripts/prepare_upstream.py --patch-only
python scripts/prepare_hwpx.py .work/hop
python scripts/patch_composition.py .work/hop
python scripts/patch_namespaces.py .work/hop/third_party/rhwp
mkdir -p .work/tooling
curl --fail --location --proto '=https' --tlsv1.2 https://github.com/wasm-bindgen/wasm-pack/releases/download/v0.14.0/wasm-pack-v0.14.0-x86_64-unknown-linux-musl.tar.gz -o .work/tooling/wasm-pack.tar.gz
printf '%s  %s\n' '278a8d668085821f4d1a637bd864f1713f872b0ae3a118c77562a308c0abfe8d' '.work/tooling/wasm-pack.tar.gz' | sha256sum --check
tar -xzf .work/tooling/wasm-pack.tar.gz -C .work/tooling
wasmpack="$root/.work/tooling/wasm-pack-v0.14.0-x86_64-unknown-linux-musl/wasm-pack"
"$wasmpack" build .work/hop/third_party/rhwp --target web --release --no-opt --out-dir "$root/.work/rebuilt-wasm" -- --locked --no-default-features --features console_error_panic_hook,wasm-api
cp .work/hop/third_party/rhwp/LICENSE .work/rebuilt-wasm/LICENSE
python scripts/wasm_artifacts.py capture .work/rebuilt-wasm
python scripts/wasm_artifacts.py install .work/rebuilt-wasm .work/hop
node --experimental-strip-types --loader ./tests/hop/loader.mjs --test tests/hop/*.test.mjs
equation_dom_deps="$root/tests/hop/equation-focus-dom"
equation_npm_global="$root/.work/equation-focus-empty-global.npmrc"
: > "$equation_npm_global"
npm ci --prefix "$equation_dom_deps" --ignore-scripts --no-audit --no-fund \
  --registry=https://registry.npmjs.org --userconfig=/dev/null --globalconfig="$equation_npm_global"
export HOP_EQUATION_FOCUS_DEPENDENCY_ROOTS="[\"$equation_dom_deps\"]"
env -u EQUATION_DIALOG_FOCUS_EDITOR -u RHWP_SOURCE -u HOP_EQUATION_FOCUS_WASM \
  HOP_EQUATION_FOCUS_PREPARED="$root/.work/hop" \
  node --test tests/hop/equation-dialog-focus.node.mjs
python e2e/check_namespaces.py .work/hop .work/hop/apps/studio-host/vendor/rhwp-core .work/namespace-green
node e2e/table_height.mjs verify .work/hop/apps/studio-host/vendor/rhwp-core .work/table-fixtures
(cd .work/hop && pnpm run test:studio && pnpm run build:studio)
python scripts/buildkit.py frontend .work/hop/apps/studio-host/dist
node e2e/generate-browser-fixtures.mjs .work/hop .work/e2e-fixtures
node e2e/generate-advanced-fixtures.mjs .work/hop .work/e2e-fixtures/advanced-owned
PYTHONPATH=e2e python e2e/advanced_edit_fixtures.py .work/e2e-fixtures/advanced-owned
node e2e/verify-advanced-fixtures.mjs .work/hop .work/e2e-fixtures/advanced-owned
