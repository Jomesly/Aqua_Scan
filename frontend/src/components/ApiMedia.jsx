/**
 * API-hosted images and files. The web app is served from the same origin as the API, so the browser sends the
 * session cookie itself: a plain `<img>` / `<a>` is all that is needed.
 */
export function ApiImage({ src, alt = '', ...props }) {
  return <img src={src} alt={alt} {...props} />;
}

export function ApiLink({ href, download, children, ...props }) {
  return (
    <a href={href} download={download} {...props}>
      {children}
    </a>
  );
}
