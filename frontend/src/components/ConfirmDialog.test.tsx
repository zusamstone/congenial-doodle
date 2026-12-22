import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { ConfirmDialog } from './ConfirmDialog';

function Page() {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Delete</button>
      {open && <ConfirmDialog title="Sure?" message="Gone." confirm="Yes" onConfirm={close} onCancel={close} />}
    </>
  );
}

it('gives the keyboard back to the button that opened it', async () => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  render(<Page />);
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await userEvent.click(screen.getByRole('button', { name: 'Yes' }));
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Delete' }));
});
