import { describe, expect, it } from 'vitest';
import { detectArtifacts } from '../detectArtifacts';

describe('detectArtifacts', () => {
  it('returns an empty array for plain text without artifacts (no false positives)', () => {
    const plain = `
      Hello! I am your AI assistant. Here is a simple explanation of our task.
      We should make sure that plain conversational sentences do not trigger artifacts.
      There is no code, no table, and no image link here.
      Just standard sentences with punctuation and numbers like 1, 2, 3.
    `;
    const result = detectArtifacts(plain);
    expect(result).toEqual([]);
  });

  it('detects code blocks with language tag', () => {
    const content = `
      Here is the implementation:
      \`\`\`typescript
      export function add(a: number, b: number): number {
        return a + b;
      }
      \`\`\`
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('code');
    expect(item.language).toBe('typescript');
    expect(item.content).toContain('return a + b;');
    expect(item.metadata?.fromContent).toBe(true);
  });

  it('detects mermaid diagrams', () => {
    const content = `
      Workflow diagram:
      \`\`\`mermaid
      graph TD
        A[Start] --> B[Process]
        B --> C[End]
      \`\`\`
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('diagram');
    expect(item.title).toBe('Mermaid Diagram');
    expect(item.content).toContain('A[Start] --> B[Process]');
    expect(item.metadata?.fromContent).toBe(true);
  });

  it('detects html blocks', () => {
    const content = `
      \`\`\`html
      <div class="card">
        <h1>Title</h1>
        <p>Paragraph text</p>
      </div>
      \`\`\`
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('html');
    expect(item.content).toContain('<div class="card">');
  });

  it('detects diff blocks', () => {
    const content = `
      \`\`\`diff
      - const x = 1;
      + const x = 2;
      \`\`\`
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('diff');
    expect(item.content).toContain('- const x = 1;');
  });

  it('detects json blocks', () => {
    const content = `
      \`\`\`json
      {
        "status": "ok",
        "count": 42
      }
      \`\`\`
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('json');
    expect(item.content).toContain('"status": "ok"');
  });

  it('detects markdown tables outside code blocks', () => {
    const content = `
      Here is the comparison table:
      
      | Name | Role | Status |
      | :--- | :--- | :--- |
      | Alice | Admin | Active |
      | Bob | Member | Pending |
      
      That concludes the summary.
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('table');
    expect(item.content).toContain('| Alice | Admin | Active |');
    expect(item.metadata?.fromContent).toBe(true);
  });

  it('detects image links', () => {
    const content = `
      Check this diagram:
      ![Architecture Diagram](https://example.com/assets/arch.png)
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('image');
    expect(item.title).toBe('Architecture Diagram');
    expect(item.url).toBe('https://example.com/assets/arch.png');
  });

  it('detects video and audio links in markdown image syntax', () => {
    const content = `
      ![Screen Recording](https://example.com/demo.mp4)
      ![Voice Note](https://example.com/audio.mp3)
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(2);
    const vid = result[0]!;
    const aud = result[1]!;
    expect(vid.kind).toBe('video');
    expect(aud.kind).toBe('audio');
  });

  it('detects PDF links in markdown text', () => {
    const content = `
      Download the spec: [System Spec](https://example.com/docs/spec.pdf)
    `;
    const result = detectArtifacts(content);
    expect(result).toHaveLength(1);
    const item = result[0]!;
    expect(item.kind).toBe('pdf');
    expect(item.url).toBe('https://example.com/docs/spec.pdf');
  });

  it('attaches sessionId and messageId when provided in options', () => {
    const content = `
      \`\`\`python
      print("Hello World")
      \`\`\`
    `;
    const result = detectArtifacts(content, { sessionId: 'sess-123', messageId: 'msg-456' });
    const item = result[0]!;
    expect(item.metadata?.sessionId).toBe('sess-123');
    expect(item.metadata?.messageId).toBe('msg-456');
  });
});
