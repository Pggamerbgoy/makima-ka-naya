/**
 * Makima v2 — High-Performance Polyglot Web Fetcher & Semantic Content Extractor
 * Runtime: Node.js (ESM, zero external npm dependencies, native fetch & stream)
 * Interface: CLI JSON protocol (stdin/args -> stdout JSON)
 */

import { parseArgs } from 'node:util';

// Default timeout in milliseconds
const DEFAULT_TIMEOUT_MS = 10000;
const DEFAULT_MAX_LENGTH = 20000;

/**
 * Normalizes URL string with protocol if missing.
 */
export function normalizeUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') return '';
    let trimmed = rawUrl.trim();
    if (!trimmed) return '';
    if (!/^https?:\/\//i.test(trimmed)) {
        trimmed = 'https://' + trimmed;
    }
    return trimmed;
}

/**
 * Strips non-content tags (script, style, nav, header, footer, aside, form, svg, iframe, noscript).
 * Extracts title and converts semantic markup into clean readable text.
 */
export function extractTextAndMetadata(html, maxLength = DEFAULT_MAX_LENGTH) {
    if (!html || typeof html !== 'string') {
        return { title: '', text: '', length: 0, truncated: false };
    }

    // 1. Extract <title>
    let title = '';
    const titleMatch = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
    if (titleMatch && titleMatch[1]) {
        title = stripInvisibleChars(decodeHtmlEntities(titleMatch[1].trim()));
    }

    // 2. Remove clutter tags and non-content elements
    let clean = html
        .replace(/<!--[\s\S]*?-->/g, '') // comments
        .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, ' ')
        .replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, ' ')
        .replace(/<nav\b[^<]*(?:(?!<\/nav>)<[^<]*)*<\/nav>/gi, ' ')
        .replace(/<header\b[^<]*(?:(?!<\/header>)<[^<]*)*<\/header>/gi, ' ')
        .replace(/<footer\b[^<]*(?:(?!<\/footer>)<[^<]*)*<\/footer>/gi, ' ')
        .replace(/<aside\b[^<]*(?:(?!<\/aside>)<[^<]*)*<\/aside>/gi, ' ')
        .replace(/<form\b[^<]*(?:(?!<\/form>)<[^<]*)*<\/form>/gi, ' ')
        .replace(/<svg\b[^<]*(?:(?!<\/svg>)<[^<]*)*<\/svg>/gi, ' ')
        .replace(/<iframe\b[^<]*(?:(?!<\/iframe>)<[^<]*)*<\/iframe>/gi, ' ')
        .replace(/<noscript\b[^<]*(?:(?!<\/noscript>)<[^<]*)*<\/noscript>/gi, ' ');

    // 3. Prioritize main / article content if present
    const articleMatch = clean.match(/<(?:article|main)[^>]*>([\s\S]*?)<\/(?:article|main)>/i);
    if (articleMatch && articleMatch[1] && articleMatch[1].trim().length > 100) {
        clean = articleMatch[1];
    }

    // 4. Preserve structural linebreaks for blocks: h1-h6, p, div, br, li, tr
    clean = clean
        .replace(/<\/(h[1-6]|p|div|tr|article|section)>/gi, '\n\n')
        .replace(/<br\s*\/?>/gi, '\n')
        .replace(/<li[^>]*>/gi, '\n• ')
        .replace(/<\/li>/gi, '')
        .replace(/<[^>]+>/g, ' '); // Strip remaining tags

    // 5. Decode HTML entities and strip invisible chars
    clean = stripInvisibleChars(decodeHtmlEntities(clean));

    // 6. Normalize whitespace while respecting linebreaks
    const lines = clean.split('\n');
    const processedLines = [];
    for (const line of lines) {
        const collapsed = line.replace(/[ \t\r\f]+/g, ' ').trim();
        if (collapsed.length > 0) {
            processedLines.push(collapsed);
        }
    }
    let text = processedLines.join('\n\n');

    // 7. Handle truncation matching Makima's exact convention
    let truncated = false;
    if (maxLength > 0 && text.length > maxLength) {
        text = text.slice(0, maxLength).trim() + `\n\n[... truncated at ${maxLength} chars]`;
        truncated = true;
    }

    return {
        title,
        text,
        length: text.length,
        truncated
    };
}

/**
 * Strips zero-width characters and invisible formatting codepoints.
 */
export function stripInvisibleChars(str) {
    if (!str) return '';
    return str.replace(/[\u200B-\u200D\uFEFF\u2060\u00AD]/g, '');
}

/**
 * Decodes standard HTML entities.
 */
export function decodeHtmlEntities(str) {
    if (!str) return '';
    return str
        .replace(/&amp;/g, '&')
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&apos;/g, "'")
        .replace(/&nbsp;/g, ' ')
        .replace(/&#(\d+);/g, (_, dec) => String.fromCharCode(dec))
        .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
}

/**
 * Fetches page over HTTP/HTTPS with redirect following and timeout.
 */
export async function fetchWebPage({
    url,
    extractText = true,
    maxLength = DEFAULT_MAX_LENGTH,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    mockHtml = null
}) {
    const normalizedUrl = normalizeUrl(url);
    if (!normalizedUrl) {
        return {
            success: false,
            url: '',
            status_code: 0,
            title: '',
            text: '',
            length: 0,
            truncated: false,
            error: 'URL cannot be empty or invalid.'
        };
    }

    // Direct mock HTML injection for test isolation without network dependency
    if (typeof mockHtml === 'string') {
        if (!extractText) {
            return {
                success: true,
                url: normalizedUrl,
                status_code: 200,
                title: '',
                text: mockHtml,
                length: mockHtml.length,
                truncated: false,
                error: null
            };
        }
        const { title, text, length, truncated } = extractTextAndMetadata(mockHtml, maxLength);
        return {
            success: true,
            url: normalizedUrl,
            status_code: 200,
            title,
            text,
            length,
            truncated,
            error: null
        };
    }

    try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);

        const response = await fetch(normalizedUrl, {
            signal: controller.signal,
            redirect: 'follow',
            headers: {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36 Makima/2.0',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                'Accept-Language': 'en-US,en;q=0.9',
            }
        });
        clearTimeout(timer);

        const statusCode = response.status;
        if (!response.ok) {
            return {
                success: false,
                url: response.url || normalizedUrl,
                status_code: statusCode,
                title: '',
                text: '',
                length: 0,
                truncated: false,
                error: `HTTP ${statusCode} ${response.statusText || 'Error'}`
            };
        }

        const html = await response.text();
        const finalUrl = response.url || normalizedUrl;

        const contentType = (response.headers.get('content-type') || '').toLowerCase();
        if (contentType && !contentType.includes('html') && !contentType.includes('text') && !contentType.includes('json') && !contentType.includes('xml')) {
            const rawDesc = `[Non-text binary content: ${contentType}]`;
            return {
                success: true,
                url: finalUrl,
                status_code: statusCode,
                title: '',
                text: rawDesc,
                length: rawDesc.length,
                truncated: false,
                error: null
            };
        }

        if (!extractText) {
            return {
                success: true,
                url: finalUrl,
                status_code: statusCode,
                title: '',
                text: html,
                length: html.length,
                truncated: false,
                error: null
            };
        }

        const { title, text, length, truncated } = extractTextAndMetadata(html, maxLength);
        return {
            success: true,
            url: finalUrl,
            status_code: statusCode,
            title,
            text,
            length,
            truncated,
            error: null
        };

    } catch (err) {
        const isTimeout = err.name === 'AbortError' || (err.message && err.message.toLowerCase().includes('abort'));
        return {
            success: false,
            url: normalizedUrl,
            status_code: 0,
            title: '',
            text: '',
            length: 0,
            truncated: false,
            error: isTimeout ? `Connection timed out after ${timeoutMs}ms` : (err.message || String(err))
        };
    }
}

// CLI Execution Entry Point
if (process.argv[1] && import.meta.url.endsWith(process.argv[1].replace(/\\/g, '/'))) {
    try {
        const { values } = parseArgs({
            options: {
                url: { type: 'string', short: 'u' },
                'max-length': { type: 'string', short: 'm' },
                'max-chars': { type: 'string' },
                timeout: { type: 'string', short: 't' },
                'raw-html': { type: 'boolean', default: false },
                'mock-html': { type: 'string' }
            },
            allowPositionals: true
        });

        const targetUrl = typeof values.url === 'string' ? values.url : (process.argv[2] || '');
        const rawLimit = values['max-length'] || values['max-chars'];
        const maxLength = rawLimit ? parseInt(rawLimit, 10) : DEFAULT_MAX_LENGTH;
        const timeoutMs = values.timeout ? parseInt(values.timeout, 10) : DEFAULT_TIMEOUT_MS;
        const extractText = !values['raw-html'];
        const mockHtml = values['mock-html'] || null;

        fetchWebPage({
            url: targetUrl,
            extractText,
            maxLength,
            timeoutMs,
            mockHtml
        }).then(result => {
            process.stdout.write(JSON.stringify(result));
            process.exitCode = result.success ? 0 : 1;
        }).catch(fatalErr => {
            process.stdout.write(JSON.stringify({
                success: false,
                url: targetUrl,
                status_code: 0,
                title: '',
                text: '',
                length: 0,
                truncated: false,
                error: fatalErr.message || String(fatalErr)
            }));
            process.exitCode = 1;
        });
    } catch (cliErr) {
        process.stdout.write(JSON.stringify({
            success: false,
            error: cliErr.message || String(cliErr)
        }));
        process.exitCode = 1;
    }
}
