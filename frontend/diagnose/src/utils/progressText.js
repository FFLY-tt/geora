// Words the page itself writes around the progress bar. The backend writes the rest (the line about what is
// happening, and the reason a check failed). All of it follows the customer text rules in CLAUDE.md.

export const WAITING_TEXT = 'Waiting for a free spot'
export const LOST_TOUCH = 'We lost touch with our servers. Check your internet connection and try again.'
export const RETRY_LABEL = 'Try again'

// A check for a new kind of product waits until we have prepared the questions. The page shows this and asks for an email.
export const REVIEW_WAIT_TEXT =
  'We are preparing questions for your kind of product. Leave your email and we will send your result within 2 working days.'
export const REVIEW_EMAIL_LABEL = 'Your email'
export const REVIEW_EMAIL_BUTTON = 'Send me the result'
export const REVIEW_EMAIL_INVALID = 'Enter a valid email first'
export const REVIEW_EMAIL_THANKS = 'Thank you. We will send your result within 2 working days.'
