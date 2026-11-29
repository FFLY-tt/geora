// One plain line about what is happening, and a bar with the percent next to it.
// The number is worked out in utils/progress.js. This component only draws it.
export default function DiagnosisProgress({ text, percent, failed = false }) {
  return (
    <div className="progress" aria-live="polite">
      <p className="progress-text">{text}</p>
      <div className="progress-row">
        <div
          className={failed ? 'progress-track progress-failed' : 'progress-track'}
          role="progressbar"
          aria-label="Progress of your check"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        >
          <div className="progress-fill" style={{ width: `${percent}%` }} />
        </div>
        <span className="progress-number">{percent}%</span>
      </div>
    </div>
  )
}
