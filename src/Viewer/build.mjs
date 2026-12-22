import { build } from 'esbuild';
import { copyFile, readFile } from 'node:fs/promises';

await build({
  entryPoints: ['viewer.js'],
  bundle: true,
  minify: true,
  target: 'es2020',
  outfile: 'dist/viewer.js',
  plugins: [{
    // Keep the pinned r169 parser, with browser text codecs and PMX 2.1
    // record widths. The preview needs skin weights, not morph evaluation.
    name: 'mmd-formats',
    setup(plugin) {
      plugin.onLoad({ filter: /mmdparser\.module\.js$/ }, async ({ path }) => {
        const source = await readFile(path, 'utf8');
        const contents = source
          .replace(/CharsetEncoder\.prototype\.s2u =[\s\S]*?64587:40657\s*};/,
            "const sjis = new TextDecoder('shift_jis'); CharsetEncoder.prototype.s2u = bytes => sjis.decode(bytes).replace(/\\uFFFD$/, '');")
          .replace('metadata.encoding = dv.getUint8();', 'dv.encoding = metadata.encoding = dv.getUint8();')
          .replace('return this.getUnicodeStrings( size );',
            "return this.encoding === 1 ? new TextDecoder().decode(new Uint8Array(this.getUint8Array(size))) : this.getUnicodeStrings(size);")
          .replace('metadata.version !== 2.1', 'metadata.version !== Math.fround(2.1)')
          .replace('p.type === 2 ) {  // BDEF4', 'p.type === 2 || p.type === 4 ) {  // BDEF4, QDEF')
          .replace('p.type === 3 ) {  // uv morph', 'p.type >= 3 && p.type <= 7 ) {  // uv morph')
          .replace('p.type === 0 ) {  // group morph',
            'p.type === 10 ) { dv.offset += pmx.metadata.rigidBodyIndexSize + 25; } else if ( p.type === 0 || p.type === 9 ) {');
        if (!contents.includes('dv.encoding =') || !contents.includes('this.encoding === 1') ||
            !contents.includes('const sjis =') || !contents.includes('BDEF4, QDEF'))
          throw new Error('Check mmdparser patches for this three revision');
        return { contents };
      });
    }
  }]
});
await copyFile('index.html', 'dist/index.html');
await copyFile('node_modules/three/LICENSE', 'dist/three-LICENSE.txt');
