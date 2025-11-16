import React from 'react';
import ClaimForm from './ClaimForm';
import './index.css';

function App() {
  return (
    <div>
      <header style={{ background: '#1e40af', color: 'white', padding: '1rem', textAlign: 'center' }}>
        <h1>Secure Insurance Claims</h1>
      </header>
      <main>
        <ClaimForm />
      </main>
      <footer style={{ textAlign: 'center', padding: '2rem', color: '#64748b', fontSize: '0.875rem' }}>
        <p>© 2025 Demo Insurance Co. All rights reserved.</p>
      </footer>
    </div>
  );
}

export default App;