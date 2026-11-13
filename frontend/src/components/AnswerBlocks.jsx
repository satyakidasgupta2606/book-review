export default function AnswerBlocks({ blocks }) {
  return (
    <div className="result-card">
      {blocks.map((b, i) => {
        if (b.type === "title") {
          return (
            <div className="block-title" key={i}>
              <span className="title">{b.title}</span>
              <span className="date">— {b.date}</span>
            </div>
          );
        }
        if (b.type === "section") {
          return (
            <div className="block-section" key={i}>
              {b.number}. {b.heading}
            </div>
          );
        }
        if (b.type === "quote") {
          return <div className="block-quote" key={i}>"{b.text}"</div>;
        }
        return <div className="block-text" key={i}>{b.text}</div>;
      })}
    </div>
  );
}
