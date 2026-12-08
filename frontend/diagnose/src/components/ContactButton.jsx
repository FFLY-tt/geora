import { CONTACT_BUTTON_TEXT } from '../utils/resultPage.js'

// The button at the bottom of the result page. Where it goes is a setting of the backend (CONTACT_URL): a booking link, or a mail to the
// team. With no address there is no button, never a dead one.
export default function ContactButton({ url }) {
  if (typeof url !== 'string' || !/^(https?:|mailto:)/i.test(url)) return null

  return (
    <p className="contact-button">
      <a className="btn-mechanical" href={url}>
        {CONTACT_BUTTON_TEXT}
      </a>
    </p>
  )
}
