// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { Menu } from '../Menu';

afterEach(() => {
  cleanup();
});

describe('Menu', () => {
  const items = [
    { id: '1', label: 'Item One', onClick: vi.fn() },
    { id: '2', label: 'Item Two', onClick: vi.fn() },
    { id: '3', label: 'Item Three', onClick: vi.fn(), disabled: true },
  ];

  it('opens when trigger is clicked', () => {
    render(<Menu trigger={<button>Open</button>} items={items} />);
    fireEvent.click(screen.getByText('Open'));
    expect(screen.getByText('Item One')).toBeTruthy();
  });

  it('closes on Escape', () => {
    render(<Menu trigger={<button>Open</button>} items={items} />);
    fireEvent.click(screen.getByText('Open'));
    expect(screen.getByText('Item One')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByText('Item One')).toBeNull();
  });

  it('calls onClick when item is clicked', () => {
    const onClick = vi.fn();
    const myItems = [{ id: '1', label: 'Click Me', onClick }];
    render(<Menu trigger={<button>Open</button>} items={myItems} />);
    fireEvent.click(screen.getByText('Open'));
    fireEvent.click(screen.getByText('Click Me'));
    expect(onClick).toHaveBeenCalled();
  });

  it('navigates cleanly with ArrowDown and End past separator entries', () => {
    const onDelete = vi.fn();
    const menuItems = [
      { id: 'rename', label: 'Rename', onClick: vi.fn() },
      { id: 'sep', label: '', onClick: vi.fn(), separator: true },
      { id: 'delete', label: 'Delete', onClick: onDelete },
    ];
    render(<Menu trigger={<button>Actions</button>} items={menuItems} />);

    fireEvent.click(screen.getByText('Actions'));
    const renameItem = screen.getByRole('menuitem', { name: 'Rename' });
    const deleteItem = screen.getByRole('menuitem', { name: 'Delete' });
    renameItem.focus();

    fireEvent.keyDown(renameItem, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(deleteItem);

    fireEvent.keyDown(deleteItem, { key: 'Home' });
    expect(document.activeElement).toBe(renameItem);

    fireEvent.keyDown(renameItem, { key: 'End' });
    expect(document.activeElement).toBe(deleteItem);
  });
});
