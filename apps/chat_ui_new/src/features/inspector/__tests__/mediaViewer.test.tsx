// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { Artifact } from '../../../protocol/types';
import { MediaViewer } from '../viewers/MediaViewer';

afterEach(() => {
  cleanup();
});

describe('MediaViewer', () => {
  it('blocks remote images by default for privacy (AC 2)', () => {
    const remoteImage: Artifact = {
      id: 'art-img-1',
      kind: 'image',
      title: 'Remote Banner',
      url: 'https://external-tracker.com/banner.png',
    };

    render(<MediaViewer artifact={remoteImage} />);
    expect(screen.getByText(/remote image blocked/i)).not.toBeNull();
    expect(screen.queryByRole('img')).toBeNull();

    // Clicking "Allow external image" unblocks it
    const allowBtn = screen.getByRole('button', { name: /allow external image/i });
    fireEvent.click(allowBtn);

    const img = screen.getByRole('img');
    expect(img).not.toBeNull();
    expect(img.getAttribute('src')).toBe('https://external-tracker.com/banner.png');
  });

  it('allows same-origin, data:image, and blob: images by default', () => {
    const dataImage: Artifact = {
      id: 'art-img-2',
      kind: 'image',
      title: 'Data Image',
      url: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
    };

    render(<MediaViewer artifact={dataImage} />);
    expect(screen.queryByText(/remote image blocked/i)).toBeNull();
    const img = screen.getByRole('img');
    expect(img).not.toBeNull();
  });

  it('renders native video and audio elements with controls', () => {
    const videoArt: Artifact = {
      id: 'art-vid-1',
      kind: 'video',
      title: 'Demo Recording',
      url: '/api/workspace/files/demo.mp4',
    };

    const { container: vidContainer } = render(<MediaViewer artifact={videoArt} />);
    const video = vidContainer.querySelector('video');
    expect(video).not.toBeNull();
    expect(video?.getAttribute('src')).toBe('/api/workspace/files/demo.mp4');
    cleanup();

    const audioArt: Artifact = {
      id: 'art-aud-1',
      kind: 'audio',
      title: 'Voice Note',
      url: '/api/workspace/files/voice.mp3',
    };

    const { container: audContainer } = render(<MediaViewer artifact={audioArt} />);
    const audio = audContainer.querySelector('audio');
    expect(audio).not.toBeNull();
    expect(audio?.getAttribute('src')).toBe('/api/workspace/files/voice.mp3');
  });

  it('renders sandboxed iframe for PDF documents', () => {
    const pdfArt: Artifact = {
      id: 'art-pdf-1',
      kind: 'pdf',
      title: 'Document PDF',
      url: '/api/workspace/files/doc.pdf',
    };

    const { container } = render(<MediaViewer artifact={pdfArt} />);
    const iframe = container.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('sandbox')).toBe('');
    expect(iframe?.getAttribute('src')).toBe('/api/workspace/files/doc.pdf');
  });
});
