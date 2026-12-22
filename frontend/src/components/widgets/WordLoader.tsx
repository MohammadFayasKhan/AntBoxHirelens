/*
 * From Uiverse.io by kennyotsu - https://uiverse.io/kennyotsu/fresh-lizard-20
 * MIT License, Copyright (c) kennyotsu (kotsu)
 */

import './WordLoader.css';

export function WordLoader({
  prefix = 'loading',
  words = ['resumes', 'rules', 'evidence', 'shortlists', 'resumes'],
}: {
  prefix?: string;
  words?: string[];
}) {
  return (
    <div className="antbox-loader-card" role="status" aria-live="polite">
      <div className="antbox-loader">
        <p>{prefix}</p>
        <div className="antbox-loader-words">
          {words.map((word, idx) => (
            <span key={`${word}-${idx}`} className="antbox-loader-word">
              {word}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
