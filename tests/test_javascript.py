"""Regression fixtures reduced from captured production build patterns."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from javascript import discover_dependencies


# Reduced from CreativeStar's webpack-b0de1fa508a584ff runtime in site.zip.
# Neither 1069 nor 5095 was observed by the original browser capture.
NEXT_RUNTIME = r'''
(function () {
  var r = {};
  r.u = e => 9677 === e ? "static/chunks/9677-7ba6c67d802b0467.js" :
    "static/chunks/" + (({389:"92e71660"})[e] || e) + "." +
    ({389:"7331e57c415599cc",1069:"c1164ce49f45674c",5095:"12d9ead941e831b0"})[e] + ".js";
  r.miniCssF = e => "static/css/3d92db7d7347ac5c.css";
  r.p = "/_next/";
  // A loader's runtime invocation is not needed to enumerate the map.
})();
'''


class WebpackDependencyTests(unittest.TestCase):
    def test_dormant_chunks_conditional_name_map_and_css(self):
        warnings = []
        urls = discover_dependencies(
            NEXT_RUNTIME,
            "https://example.org/_next/static/chunks/webpack-build.js?dpl=dpl_fixture",
            warnings=warnings,
        )
        self.assertEqual(set(urls), {
            "https://example.org/_next/static/chunks/1069.c1164ce49f45674c.js?dpl=dpl_fixture",
            "https://example.org/_next/static/chunks/5095.12d9ead941e831b0.js?dpl=dpl_fixture",
            "https://example.org/_next/static/chunks/92e71660.7331e57c415599cc.js?dpl=dpl_fixture",
            "https://example.org/_next/static/chunks/9677-7ba6c67d802b0467.js?dpl=dpl_fixture",
            "https://example.org/_next/static/css/3d92db7d7347ac5c.css?dpl=dpl_fixture",
        })
        self.assertEqual(warnings, [])
        self.assertFalse(any("undefined" in url for url in urls))

    def test_function_style_map_and_cdn_public_path(self):
        script = '''
          n.u = function(chunkId) { return "js/" + chunkId + "." +
            {4:"hash4", 5:"hash5"}[chunkId] + ".chunk.js"; };
          n.miniCssF = (id) => "css/" + {4:"style4", 5:"style5"}[id] + ".css";
          n.p = "https://cdn.example.org/" + "v2/";
        '''
        urls = discover_dependencies(script, "https://example.org/app/runtime.js")
        self.assertEqual(set(urls), {
            "https://cdn.example.org/v2/js/4.hash4.chunk.js",
            "https://cdn.example.org/v2/js/5.hash5.chunk.js",
            "https://cdn.example.org/v2/css/style4.css",
            "https://cdn.example.org/v2/css/style5.css",
        })

    def test_strings_as_chunk_ids_and_undefined_entries(self):
        script = '''
          __webpack_require__.p = "/assets/";
          __webpack_require__.u = id => ({editor:"editor.123.js", settings:"settings.456.js"})[id];
          __webpack_require__.miniCssF = id => "css/" +
            ({editor:"pretty", ghost:"unused"})[id] + "." + ({editor:"abc"})[id] + ".css";
        '''
        self.assertEqual(set(discover_dependencies(script, "https://example.org/x.js")), {
            "https://example.org/assets/editor.123.js",
            "https://example.org/assets/settings.456.js",
            "https://example.org/assets/css/pretty.abc.css",
        })

    def test_prefix_is_concatenated_not_urljoined(self):
        script = 'r.p="/build-prefix-";r.u=id=>({7:"seven.js"})[id];'
        self.assertEqual(discover_dependencies(script, "https://example.org/app.js"),
                         ("https://example.org/build-prefix-seven.js",))

    def test_explicit_chunk_query_preserved_no_secret_propagation(self):
        script = 'r.p="/_next/";r.u=id=>({1:"one.js?dpl=target",2:"two.js"})[id];'
        urls = discover_dependencies(script, "https://example.org/runtime.js?secret=private&dpl=source")
        self.assertEqual(set(urls), {
            "https://example.org/_next/one.js?dpl=target",
            "https://example.org/_next/two.js?dpl=source",
        })
        self.assertFalse(any("secret" in url for url in urls))

    def test_separate_runtime_identifiers_do_not_share_public_paths(self):
        script = 'r.p="/first/";r.u=i=>({1:"one.js"})[i];s.p="/second/";s.u=i=>({2:"two.js"})[i];'
        self.assertEqual(set(discover_dependencies(script, "https://example.org/app.js")), {
            "https://example.org/first/one.js", "https://example.org/second/two.js",
        })

    def test_dynamic_or_missing_public_path_is_reported_not_guessed(self):
        for setup in ('', 'r.p=window.assetBase;', 'r.p="/old/";r.p=window.newBase;'):
            with self.subTest(setup=setup):
                warnings = []
                urls = discover_dependencies(setup + 'r.u=i=>({1:"one.js"})[i];',
                                             "https://example.org/app.js", warnings=warnings)
                self.assertEqual(urls, ())
                self.assertTrue(any("publicPath" in message for message in warnings))

    def test_relative_public_path_needs_document_context(self):
        script = 'r.p="assets/";r.u=i=>({1:"one.js"})[i];'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/js/runtime.js", warnings=warnings), ())
        self.assertTrue(warnings)
        self.assertEqual(discover_dependencies(script, "https://example.org/js/runtime.js",
                                              document_url="https://example.org/editor/"),
                         ("https://example.org/editor/assets/one.js",))

    def test_empty_public_path_needs_document_context(self):
        script = 'r.p="";r.u=i=>({1:"one.js"})[i];'
        self.assertEqual(discover_dependencies(script, "https://example.org/js/runtime.js",
                                              document_url="https://example.org/editor/"),
                         ("https://example.org/editor/one.js",))

    def test_unsupported_function_is_reported_and_never_invoked(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "executed"
            malicious = 'r.p="/";r.u=id=>require("fs").writeFileSync(' + repr(str(marker)) + ',"oops");'
            warnings = []
            with patch("subprocess.run", side_effect=AssertionError("must not execute JavaScript")):
                self.assertEqual(discover_dependencies(malicious, "https://example.org/app.js", warnings=warnings), ())
            self.assertFalse(marker.exists())
            self.assertTrue(any("not fully resolved" in message for message in warnings))

    def test_oversized_generated_filename_is_bounded(self):
        script = 'r.p="/";r.u=i=>"' + "x" * 8192 + '"+({1:"one",2:"two"})[i]+".js";'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/app.js", warnings=warnings), ())
        self.assertTrue(any("length limit" in message for message in warnings))

    def test_minified_library_properties_are_not_reported_as_webpack(self):
        script = 'this.u=123;n.u=function(x){return x.unrelated()};r.u=e=>"ordinary text";'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/app.js", warnings=warnings), ())
        self.assertEqual(warnings, [])

    def test_arbitrary_hash_objects_and_code_in_strings_are_not_manifests(self):
        script = r'''
          const dictionary={1069:"c1164ce49f45674c",5095:"12d9ead941e831b0"};
          const documentation='r.p="/";r.u=e=>({1:"oops.js"})[e]; import("./never.js")';
          const regex=/import\("\.\/regex.js"\)/;
          // import("./comment.js");
          /* r.p="/"; r.u=e=>({2:"comment.js"})[e]; */
        '''
        self.assertEqual(discover_dependencies(script, "https://example.org/app.js"), ())


class ModuleDependencyTests(unittest.TestCase):
    def test_esm_import_export_and_literal_dynamic_import(self):
        script = '''
          import "./boot.js";
          import React from "react";
          import {feature as alias} from "../feature.mjs?v=2";
          export {other} from "https://cdn.example.org/other.js";
          export * from "/shared.js";
          const lazy = import("./panel.js", {with:{type:"javascript"}});
          const json = import("./data.json", {with:{type:"json"}});
        '''
        self.assertEqual(set(discover_dependencies(script, "https://example.org/js/main.js?dpl=only-runtime")), {
            "https://example.org/js/boot.js",
            "https://example.org/feature.mjs?v=2",
            "https://cdn.example.org/other.js",
            "https://example.org/shared.js",
            "https://example.org/js/panel.js",
            "https://example.org/js/data.json",
        })

    def test_new_url_module_workers_and_resources(self):
        script = '''
          const worker = new Worker(new URL("./worker.js", import.meta.url), {type:"module"});
          const wasm = new URL("./engine.wasm", import.meta.url);
          const image = new URL(`../images/icon.png`, import.meta.url);
          const rootWorker = new SharedWorker("/shared-worker.js");
          const arbitrary = new URL("./not-resolved.js", getBase());
        '''
        self.assertEqual(set(discover_dependencies(script, "https://example.org/js/main.js")), {
            "https://example.org/js/worker.js", "https://example.org/js/engine.wasm",
            "https://example.org/images/icon.png", "https://example.org/shared-worker.js",
        })

    def test_direct_relative_worker_uses_document_url(self):
        script = 'new Worker("./worker.js");'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/js/main.js", warnings=warnings), ())
        self.assertTrue(any("document URL" in warning for warning in warnings))
        self.assertEqual(discover_dependencies(script, "https://example.org/js/main.js",
                                              document_url="https://example.org/tools/editor/"),
                         ("https://example.org/tools/editor/worker.js",))

    def test_dynamic_targets_are_not_invented(self):
        script = 'import("./" + name + ".js"); import(`./${name}.js`); new URL(`./${name}.wasm`,import.meta.url);'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/main.js", warnings=warnings), ())
        self.assertTrue(any("nonliteral" in warning for warning in warnings))

    def test_regex_after_control_condition_is_not_an_import(self):
        script = r'''if (ready()) /import(".\/regex.js")/.test(text); import("./real.js");'''
        self.assertEqual(discover_dependencies(script, "https://example.org/main.js"),
                         ("https://example.org/real.js",))

    def test_protocols_credentials_and_controls_are_rejected(self):
        script = r'''
          import "data:text/javascript,alert(1)";
          import "javascript:alert(1)";
          import "https://user:password@example.org/secret.js";
          new URL("blob:fake", import.meta.url);
          new URL("\u0000bad.js", import.meta.url);
          import "./real\x2ejs";
        '''
        self.assertEqual(discover_dependencies(script, "https://example.org/main.js"),
                         ("https://example.org/real.js",))

    def test_vite_map_finds_lazy_css_at_output_base(self):
        script = '''
          const __vite__mapDeps=(i,m=__vite__mapDeps,d=(m.f||(m.f=[
            "assets/Editor-hash.js","assets/Editor-style.css","assets/Renderer-hash.js"
          ])))=>i.map(i=>d[i]);
          const load = () => __vitePreload(()=>import("./Editor-hash.js"),__vite__mapDeps([0,1]));
        '''
        warnings = []
        urls = discover_dependencies(script, "https://example.org/app/assets/main-hash.js", warnings=warnings)
        self.assertEqual(set(urls), {
            "https://example.org/app/assets/Editor-hash.js",
            "https://example.org/app/assets/Editor-style.css",
            "https://example.org/app/assets/Renderer-hash.js",
        })
        self.assertEqual(len(urls), 3)  # Dynamic import and table deduplicate.
        self.assertEqual(warnings, [])

    def test_vite_unknown_base_is_reported(self):
        script = 'const __vite__mapDeps=(i,m=__vite__mapDeps,d=(m.f||(m.f=["assets/lazy.js"])))=>i.map(i=>d[i]);'
        warnings = []
        self.assertEqual(discover_dependencies(script, "https://example.org/bootstrap.js", warnings=warnings), ())
        self.assertTrue(any("output base" in warning for warning in warnings))

    def test_malformed_and_deep_sources_fail_closed(self):
        for script in ('import "unterminated', 'r.p="/";r.u=i=>' + '(' * 150 + 'i' + ')' * 150 + ';'):
            with self.subTest(script=script[:30]):
                warnings = []
                self.assertEqual(discover_dependencies(script, "https://example.org/app.js", warnings=warnings), ())
                self.assertTrue(warnings)


if __name__ == "__main__":
    unittest.main()
