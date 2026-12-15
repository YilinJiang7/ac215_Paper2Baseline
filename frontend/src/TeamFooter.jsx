import showcaseQr from './assets/showcase-qr.png';

const APP_URL = 'http://34.133.236.188/';
const MEMBERS = ['Mingjiao Diao', 'Tong Zhou', 'Ylesia Wu', 'Hezi Jiang', 'Yilin Jiang'];

export default function TeamFooter() {
  return (
    <footer className="team-footer">
      <section className="team-card" aria-labelledby="team-heading">
        <div className="team-info">
          <p className="team-eyebrow">Harvard · AC215</p>
          <h2 id="team-heading">Meet the team</h2>
          <p className="team-description">
            We’re building Paper2Baseline to help researchers turn papers into runnable experiments.
            Built by a team of Harvard students for AC215.
          </p>
          <ul className="team-members" aria-label="Team members">
            {MEMBERS.map((name) => <li key={name}>{name}</li>)}
          </ul>
        </div>
        <figure className="team-qr">
          <a href={APP_URL} target="_blank" rel="noopener noreferrer" aria-label="Open Paper2Baseline in a new tab">
            <img src={showcaseQr} alt="QR code for opening Paper2Baseline" width="198" height="198" />
          </a>
          <figcaption>
            <strong>Scan to try the app</strong>
            <span>Open Paper2Baseline on your phone.</span>
          </figcaption>
        </figure>
      </section>
    </footer>
  );
}
