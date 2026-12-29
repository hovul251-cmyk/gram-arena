import { useEffect, useState } from 'react';

type AvatarProps = {
  name: string;
  photoUrl?: string | null;
  size?: 'sm' | 'md';
};

/** Круглый аватар с фото или первой буквой имени. */
export function Avatar({ name, photoUrl, size = 'sm' }: AvatarProps) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [photoUrl]);

  const initial = (name.trim().charAt(0) || '?').toUpperCase();

  return (
    <span className={`avatar-chip avatar-${size}`} aria-hidden="true">
      {photoUrl && !failed ? (
        <img
          src={photoUrl}
          alt=""
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
        />
      ) : (
        <span>{initial}</span>
      )}
    </span>
  );
}
