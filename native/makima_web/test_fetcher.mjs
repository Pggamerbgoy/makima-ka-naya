/**
 * Standalone Unit Tests for Makima Web Fetcher (Node.js ESM)
 * Runs independent of Python or Makima core.
 */

import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import {
    normalizeUrl,
    extractTextAndMetadata,
    decodeHtmlEntities,
    fetchWebPage
} from './fetcher.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

async function runTests() {
    console.log('[STAGE 2] Starting Standalone Node.js Web Fetcher Tests...\n');

    // Test 1: URL Normalization
    console.log('Test 1: URL Normalization...');
    assert.equal(normalizeUrl('example.com'), 'https://example.com');
    assert.equal(normalizeUrl('http://test.org'), 'http://test.org');
    assert.equal(normalizeUrl('   https://makima.ai/docs   '), 'https://makima.ai/docs');
    assert.equal(normalizeUrl(''), '');
    console.log('  -> PASS: URL normalization verified.');

    // Test 2: HTML Entity Decoding
    console.log('Test 2: HTML Entity Decoding...');
    assert.equal(decodeHtmlEntities('&amp; &lt; &gt; &quot; &#39; &nbsp;'), '& < > " \'  ');
    assert.equal(decodeHtmlEntities('&#65;&#66;&#67;'), 'ABC');
    assert.equal(decodeHtmlEntities('&#x41;&#x42;&#x43;'), 'ABC');
    console.log('  -> PASS: Entity decoding verified.');

    // Test 3: HTML Sanitization & Metadata Extraction
    console.log('Test 3: HTML Sanitization & Text Extraction...');
    const sampleHtml = `
    <!DOCTYPE html>
    <html>
    <head>
        <title>Makima Autonomous Kernel &amp; Architecture</title>
        <style>body { font-family: sans-serif; }</style>
        <script>console.log('tracker()');</script>
    </head>
    <body>
        <nav><a href="/home">Home</a></nav>
        <header>Top Announcement Banner</header>
        <main>
            <h1>Makima v2 Kernel Operational</h1>
            <p>Makima v2 combines dynamic Pareto routing with modular Hermes execution.</p>
            <p>Direct Win32, WinRT, and ConPTY access ensures high performance.</p>
            <ul>
                <li>Zero-cost IPC</li>
                <li>Polyglot micro-workers</li>
            </ul>
        </main>
        <footer>Copyright 2026</footer>
    </body>
    </html>
    `;

    const parsed = extractTextAndMetadata(sampleHtml, 20000);
    assert.equal(parsed.title, 'Makima Autonomous Kernel & Architecture');
    assert.ok(parsed.text.includes('Makima v2 Kernel Operational'));
    assert.ok(parsed.text.includes('Polyglot micro-workers'));
    assert.ok(!parsed.text.includes('tracker()'), 'Scripts must be stripped');
    assert.ok(!parsed.text.includes('Top Announcement Banner'), 'Header must be stripped');
    assert.ok(!parsed.text.includes('Copyright 2026'), 'Footer must be stripped');
    assert.equal(parsed.truncated, false);
    console.log('  -> PASS: Sanitization and metadata extraction verified.');

    // Test 4: Truncation
    console.log('Test 4: Length Truncation...');
    const truncParsed = extractTextAndMetadata(sampleHtml, 40);
    assert.equal(truncParsed.truncated, true);
    assert.ok(truncParsed.text.includes('[... truncated at 40 chars]'));
    console.log('  -> PASS: Truncation verified.');

    // Test 5: In-Memory Mock Fetch
    console.log('Test 5: Mock HTML Fetch...');
    const mockRes = await fetchWebPage({
        url: 'makima.ai/docs',
        mockHtml: sampleHtml,
        extractText: true,
        maxLength: 500
    });
    assert.equal(mockRes.success, true);
    assert.equal(mockRes.status_code, 200);
    assert.equal(mockRes.url, 'https://makima.ai/docs');
    assert.equal(mockRes.title, 'Makima Autonomous Kernel & Architecture');
    assert.ok(mockRes.text.includes('Makima v2 Kernel Operational'));
    console.log('  -> PASS: Mock fetch verified.');

    // Test 6: CLI Subprocess Execution (JSON stdout verification)
    console.log('Test 6: CLI Subprocess Execution via Node CLI...');
    const fetcherScript = join(__dirname, 'fetcher.mjs');
    const cliProc = spawnSync(process.execPath, [
        fetcherScript,
        '--url', 'makima.ai/docs',
        '--mock-html', sampleHtml
    ], { encoding: 'utf-8' });

    assert.equal(cliProc.status, 0, `CLI failed with error: ${cliProc.stderr}`);
    const cliOutput = JSON.parse(cliProc.stdout.trim());
    assert.equal(cliOutput.success, true);
    assert.equal(cliOutput.title, 'Makima Autonomous Kernel & Architecture');
    assert.equal(cliOutput.status_code, 200);
    console.log('  -> PASS: CLI JSON subprocess execution verified.');

    // Test 7: CLI Error Handling for Empty URL
    console.log('Test 7: Empty URL handling...');
    const errProc = spawnSync(process.execPath, [
        fetcherScript,
        '--url', ''
    ], { encoding: 'utf-8' });
    const errOutput = JSON.parse(errProc.stdout.trim());
    assert.equal(errOutput.success, false);
    assert.ok(errOutput.error.includes('URL cannot be empty'));
    console.log('  -> PASS: Empty URL error handling verified.');

    console.log('\n[SUCCESS] All 7 Standalone Node.js Fetcher tests PASSED!\n');
}

runTests().catch(err => {
    console.error('\n[FAIL] Test suite encountered an error:', err);
    process.exit(1);
});
