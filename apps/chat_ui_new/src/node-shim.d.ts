interface DirentShim {
  name: string;
  isDirectory(): boolean;
}

declare module 'fs' {
  export function existsSync(path: string): boolean;
  export function readFileSync(path: string, encoding: string): string;
  export function readdirSync(path: string, options: { withFileTypes: true }): DirentShim[];
  export function readdirSync(path: string): string[];
}

declare module 'path' {
  export function resolve(...paths: string[]): string;
  export function join(...paths: string[]): string;
}

declare const __dirname: string;
