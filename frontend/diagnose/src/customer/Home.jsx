import { External } from '../admin/Markdown'
import { siteName } from '../utils/text'
import { clean, dateText, pagesText, thisWeek, titleText } from './words'

function Line({ pieces }) {
  return (
    <p className="lead">
      {pieces.map((piece, index) => (typeof piece === 'string' ? <span key={index}>{piece}</span> : <External key={index}>{clean(piece.external)}</External>))}
    </p>
  )
}

export function ThisWeek({ week, name }) {
  const view = thisWeek(week, name)
  return (
    <section className="panel" aria-label="This week">
      <h2>This week</h2>
      {view.state ? (
        <div className="chips">
          <span className={`chip ${view.state === 'Mentioned' ? 'chip-good' : ''}`}>{view.state}</span>
          {view.direction ? <span className={`chip ${view.direction === 'Up' ? 'chip-good' : view.direction === 'Down' ? 'chip-bad' : ''}`}>{view.direction}</span> : null}
        </div>
      ) : null}
      {view.lines.map((pieces, index) => (
        <Line key={index} pieces={pieces} />
      ))}
    </section>
  )
}

export function Waiting({ waiting, withUs, onOpen }) {
  return (
    <section className="panel" aria-label="Waiting for you">
      <h2>Waiting for you</h2>
      {waiting.length === 0 ? (
        <p className="empty">Nothing is waiting for you. We will tell you when a new draft is ready.</p>
      ) : (
        <ul className="task-list">
          {waiting.map((item) => (
            <li key={item.id} className="task-row">
              <div>
                <span className="task-title">
                  <External>{clean(item.title)}</External>
                </span>
                {item.description ? (
                  <span className="task-meta">
                    <External>{clean(item.description)}</External>
                  </span>
                ) : null}
              </div>
              <button type="button" className="button button-main" onClick={() => onOpen(item.id)}>
                Read and decide
              </button>
            </li>
          ))}
        </ul>
      )}
      {withUs.length > 0 ? (
        <>
          <h3>With our team</h3>
          <p className="hint">You asked for changes on these drafts. We will bring each one back after we change it and check the facts again.</p>
          <ul className="task-list">
            {withUs.map((item) => (
              <li key={item.id} className="task-row">
                <div>
                  <span className="task-title">
                    <External>{clean(item.title)}</External>
                  </span>
                  <span className="task-meta">
                    You asked: <External>{clean(item.reason)}</External>
                  </span>
                </div>
                <button type="button" className="link-button" onClick={() => onOpen(item.id)}>
                  Look at it
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  )
}

export function Delivered({ delivered }) {
  return (
    <section className="panel" aria-label="Delivered">
      <h2>Delivered</h2>
      <p className="big-number">{pagesText(delivered.count)}</p>
      {delivered.count === 0 ? (
        <p className="empty">Nothing has been delivered yet. Each page we publish for you will be listed here, with proof.</p>
      ) : (
        delivered.months.map((month) => (
          <div key={month.month}>
            <h3>{month.label}</h3>
            {month.items.map((item) => (
              <div key={item.id} className="delivered-row">
                <a href={item.link} target="_blank" rel="noreferrer noopener">
                  <External>{titleText(item.title, item.link)}</External>
                </a>
                <p className="task-meta">
                  Live on <External>{siteName(item.link)}</External> since {dateText(item.published_at)}. Approved by <External>{item.approved_by}</External>.
                </p>
              </div>
            ))}
          </div>
        ))
      )}
    </section>
  )
}

export default function Home({ home, onOpen }) {
  return (
    <>
      <ThisWeek week={home.this_week} name={home.company.name} />
      <Waiting waiting={home.waiting} withUs={home.with_us} onOpen={onOpen} />
      <Delivered delivered={home.delivered} />
    </>
  )
}
