import axios from 'axios';

const API_URL = process.env.REACT_APP_API_URL || 'https://YOUR_API_ID.execute-api.REGION.amazonaws.com/prod';

const api = axios.create({
  baseURL: API_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

export const submitClaim = async (formData) => {
  const payload = {
    email: formData.email,
    phone: formData.phone,
    policyNumber: formData.policyNumber,
    incidentDate: formData.incidentDate,
    description: formData.description,
    amount: parseFloat(formData.amount),
    consent: formData.consent,
    documents: await Promise.all(
      formData.documents.map(async (file) => {
        const base64 = await fileToBase64(file);
        return {
          name: file.name,
          type: file.type,
          content: base64.split(',')[1], // Remove data:URL prefix
        };
      })
    ),
  };

  const response = await api.post('/claims', payload);
  return response.data;
};

const fileToBase64 = (file) => {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);
    reader.onload = () => resolve(reader.result);
    reader.onerror = (error) => reject(error);
  });
};