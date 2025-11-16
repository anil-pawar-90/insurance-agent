import React, { useState } from 'react';
import { useFormik } from 'formik';
import * as Yup from 'yup';
import { useDropzone } from 'react-dropzone';
import { submitClaim } from './api';

const validationSchema = Yup.object({
  email: Yup.string().email('Invalid email').required('Required'),
  phone: Yup.string().matches(/^\+1\d{10}$/, 'Must be +1XXXXXXXXXX').required('Required'),
  policyNumber: Yup.string().matches(/^POL-\d{8}$/, 'Must be POL-XXXXXXXX').required('Required'),
  incidentDate: Yup.date().max(new Date(), 'Cannot be future').required('Required'),
  description: Yup.string().min(20, 'Too short').required('Required'),
  amount: Yup.number().positive().max(100000, 'Max $100,000').required('Required'),
  consent: Yup.boolean().oneOf([true], 'You must agree'),
});

export default function ClaimForm() {
  const [submitStatus, setSubmitStatus] = useState(null);
  const [claimId, setClaimId] = useState(null);

  const formik = useFormik({
    initialValues: {
      email: '',
      phone: '',
      policyNumber: '',
      incidentDate: '',
      description: '',
      amount: '',
      consent: false,
      documents: [],
    },
    validationSchema,
    onSubmit: async (values, { setSubmitting }) => {
      try {
        setSubmitStatus('submitting');
        const result = await submitClaim(values);
        setClaimId(result.claim_id);
        setSubmitStatus('success');
      } catch (error) {
        setSubmitStatus('error');
        console.error(error);
      } finally {
        setSubmitting(false);
      }
    },
  });

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop: (acceptedFiles) => {
      formik.setFieldValue('documents', [
        ...formik.values.documents,
        ...acceptedFiles,
      ]);
    },
    accept: {
      'image/*': ['.png', '.jpg', '.jpeg'],
      'application/pdf': ['.pdf'],
    },
  });

  if (submitStatus === 'success') {
    return (
      <div className="container">
        <div className="card">
          <h1>Claim Submitted!</h1>
          <div className="success">
            <p><strong>Claim ID:</strong> {claimId}</p>
            <p>We’ve received your claim and will process it shortly.</p>
            <p>You’ll get updates via email and SMS.</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="container">
      <div className="card">
        <h1>File a Claim</h1>
        <p>Submit your insurance claim in minutes. Our AI will review and guide you.</p>

        <form onSubmit={formik.handleSubmit}>
          <div className="mb-4">
            <label className="label">Email</label>
            <input
              className="input"
              {...formik.getFieldProps('email')}
              type="email"
            />
            {formik.touched.email && formik.errors.email && (
              <div className="error">{formik.errors.email}</div>
            )}
          </div>

          <div className="mb-4">
            <label className="label">Phone (SMS updates)</label>
            <input
              className="input"
              {...formik.getFieldProps('phone')}
              placeholder="+15551234567"
            />
            {formik.touched.phone && formik.errors.phone && (
              <div className="error">{formik.errors.phone}</div>
            )}
          </div>

          <div className="mb-4">
            <label className="label">Policy Number</label>
            <input
              className="input"
              {...formik.getFieldProps('policyNumber')}
              placeholder="POL-20250101"
            />
            {formik.touched.policyNumber && formik.errors.policyNumber && (
              <div className="error">{formik.errors.policyNumber}</div>
            )}
          </div>

          <div className="mb-4">
            <label className="label">Incident Date</label>
            <input
              className="input"
              {...formik.getFieldProps('incidentDate')}
              type="date"
            />
            {formik.touched.incidentDate && formik.errors.incidentDate && (
              <div className="error">{formik.errors.incidentDate}</div>
            )}
          </div>

          <div className="mb-4">
            <label className="label">Damage Description</label>
            <textarea
              className="textarea"
              {...formik.getFieldProps('description')}
              rows="4"
            />
            {formik.touched.description && formik.errors.description && (
              <div className="error">{formik.errors.description}</div>
            )}
          </div>

          <div className="mb-4">
            <label className="label">Estimated Claim Amount ($)</label>
            <input
              className="input"
              {...formik.getFieldProps('amount')}
              type="number"
              min="1"
              max="100000"
            />
            {formik.touched.amount && formik.errors.amount && (
              <div className="error">{formik.errors.amount}</div>
            )}
          </div>

          <div className="mb-4">
            <div
              {...getRootProps()}
              className={`dropzone ${isDragActive ? 'dropzone-active' : ''}`}
            >
              <input {...getInputProps()} />
              <p>Drag & drop documents here, or click to select</p>
              <p><small>Images (JPG, PNG) or PDF</small></p>
            </div>
            {formik.values.documents.length > 0 && (
              <div className="file-list">
                {formik.values.documents.map((file, i) => (
                  <div key={i} className="file-item">
                    <span>{file.name}</span>
                    <button
                      type="button"
                      onClick={() => {
                        formik.setFieldValue(
                          'documents',
                          formik.values.documents.filter((_, idx) => idx !== i)
                        );
                      }}
                      style={{ background: 'none', border: 'none', color: '#ef4444', cursor: 'pointer' }}
                    >
                      Remove
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="mb-4">
            <label>
              <input
                type="checkbox"
                {...formik.getFieldProps('consent')}
                checked={formik.values.consent}
              />{' '}
              I consent to data processing and contact via email/SMS
            </label>
            {formik.touched.consent && formik.errors.consent && (
              <div className="error">{formik.errors.consent}</div>
            )}
          </div>

          <button
            type="submit"
            disabled={formik.isSubmitting}
            className="btn"
            style={{ width: '100%', fontSize: '1.1rem' }}
          >
            {formik.isSubmitting ? (
              <>
                <div className="spinner" style={{ width: 20, height: 20, display: 'inline-block', marginRight: 8 }}></div>
                Submitting...
              </>
            ) : (
              'Submit Claim'
            )}
          </button>

          {submitStatus === 'error' && (
            <div className="error" style={{ marginTop: '1rem', textAlign: 'center' }}>
              Submission failed. Please try again.
            </div>
          )}
        </form>

        // Add after form
        <div style={{ marginTop: '2rem', textAlign: 'center' }}>
        <button
            type="button"
            onClick={() => window.open('/chat.html', '_blank')}
            className="btn"
            style={{ background: '#10b981' }}
        >
            Open Live Chat
        </button>
        </div>
      </div>
    </div>
  );
}


