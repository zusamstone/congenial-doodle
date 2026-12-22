import { useEffect, useRef } from 'react';

interface Props {
  title: string;
  message: string;
  confirm: string;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({ title, message, confirm, onConfirm, onCancel }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);
  return (
    <dialog
      ref={dialog}
      onCancel={onCancel}
      onClick={(event) => event.target === event.currentTarget && onCancel()}
      aria-labelledby="confirm-title"
      className="m-auto w-full max-w-sm rounded-2xl border bg-raised text-text shadow-xl backdrop:bg-black/50"
    >
      <div className="p-5">
        <h2 id="confirm-title" className="font-semibold">
          {title}
        </h2>
        <p className="mt-2 text-sm break-words text-muted">{message}</p>
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn-plain" onClick={onCancel}>
            Cancel
          </button>
          <button className="btn bg-bad text-bg hover:opacity-90" onClick={onConfirm}>
            {confirm}
          </button>
        </div>
      </div>
    </dialog>
  );
}
