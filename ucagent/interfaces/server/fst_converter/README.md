
# Browser FST fallback converter

The bundled Surfer page uses this WebAssembly module to check for ARRAY,
ENUM, or PACK hierarchy attributes before loading an FST. The browser Web
Worker passes compatible FST through and converts matching files to VCD for
display. The workspace recording stays intact. When browser cache storage is
available, the fallback caches only converted VCD data.

From the repository root, build the checked-in browser artifact using the
dependencies in `Cargo.lock`:

```bash
rustup target add wasm32-unknown-unknown
CARGO_TARGET_DIR=/tmp/ucagent-fst-converter-target \
  cargo build --manifest-path ucagent/interfaces/server/fst_converter/Cargo.toml \
  --locked --lib --release --target wasm32-unknown-unknown
cp /tmp/ucagent-fst-converter-target/wasm32-unknown-unknown/release/ucagent_fst_converter.wasm \
  ucagent/interfaces/server/static/surfer/fst-converter.wasm
```

When conversion behavior changes, update `CONVERTER_VERSION` in
`../static/surfer/fst-fallback.js` and the matching version in `CONVERTER_URL` in
`../static/surfer/fst-fallback-worker.js`. These version the converted-data cache
and the WebAssembly URL, respectively.

The converter uses [`fst-reader` 0.17.0](https://docs.rs/crate/fst-reader/0.17.0),
distributed under the BSD-3-Clause license.
