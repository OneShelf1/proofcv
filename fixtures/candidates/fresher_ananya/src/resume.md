<!--
Source for inputs/old_resume.pdf (fictional candidate). make.py renders this line by line.
Directives (one per line):
  !title TEXT          big centred underlined title
  !photo TEXT          box in the top-right corner with TEXT inside
  !name TEXT           centred bold name
  !center TEXT         centred line
  ## TEXT              section heading (bold, underlined, grey band)
  !rowh a | b | c ...  table header row (bold); columns are fixed in make.py
  !row a | b | c ...   table row
  !kv KEY : VALUE      key at left, ": VALUE" aligned in a second column
  !bold TEXT           bold line
  !sign LEFT || RIGHT  LEFT at the margin, RIGHT right-aligned on the same line
  !pagebreak           start a new page
  - TEXT               bullet (wrapped)
  (blank)              small vertical gap
  anything else        paragraph (wrapped)
-->
!title RESUME
!photo [PHOTO]
!name ANANYA SURESH KULKARNI
!center Mob: 9000000042 | Email: ananya.kulkarni@example.com
!center LinkedIn: linkedin.com/in/ananyak-fixture | GitHub: github.com/ananyak-fixture

## CAREER OBJECTIVE
To work in a challenging and dynamic environment where I can utilize my skills and knowledge for the growth of the organization as well as for my personal growth.

## EDUCATIONAL QUALIFICATIONS
!rowh Course | Institute | Board / Univ. | Year | Marks
!row B.Tech (Computer Engg.) | Mulshi Valley College of Engineering, Pune | Autonomous | 2022-26 | 84%
!row HSC (XII, Science) | Shri Samarth Junior College, Pune | State Board | 2022 | 86.50%
!row SSC (X) | Navchaitanya English Medium School, Pune | State Board | 2020 | 92.40%

B.Tech CGPA: 8.4/10 (upto Sem VI)

## TECHNICAL SKILLS
!kv Programming Languages : C, C++, Java, Python
!kv Web Technologies : HTML, CSS, JavaScript, React.js, Node.js, Express.js
!kv Database : MySQL, Mongo DB
!kv Tools / Others : Git, Tensorflow, MS Office

## WORK EXPERIANCE / INTERNSHIP
!bold Software Developer Intern, Ambar Fintech Labs Pvt. Ltd., Pune (15/05/2025 - 14/07/2025)
- Worked on payments module of the merchant app.
- Responsible for testing of API's.
- Developed REST APIs using Node.js and Express for merchant onboarding.
- Reduced API response time by 30% by adding Redis caching to the merchant dashboard API.
- Attended daily stand-ups and learnt Agile methodology.
!pagebreak
## ACADEMIC PROJECTS
!bold 1. Krishi Mitra - Crop Disease Detection App (Aug 2024 - Oct 2024)
Technologies: Python, Tensorflow, Flask, Android (Java)
- Built a CNN model to detect crop leaf diseases from photos with 91% accuracy on a test set of 2,000 images.
- Finalist at Deccan CodeSprint 2024 Hackthon (Top 8 out of 150 teams).
- Made the Flask API and helped in Android app.

!bold 2. Campus Canteen Pre-order System (Jan 2025 - Mar 2025)
Technologies: MongoDB, Express, React, Node (MERN)
- Made a web app for students to pre-order food from college canteen.
- Used by around 300 students in the hostel.

!bold 3. Library Management System (Mini Project, Sem IV, 2024)
Technologies: Java, MySQL
- Made a library management system in Java with MySQL database.
- Handled issue/return of books and fine calculation.

## CERTIFICATIONS
- Programming, Data Structures and Algorithms using Python - Bharat Open Learning (12 week course, Jan-Apr 2025). Elite certificate, score 78%.

## ACHEIVEMENTS
- Global Rank 212 out of 9,500+ participants in CodeYatra Long Challenge (Oct 2024).
- 3 star coder on CodeYatra, max rating 1650.

## EXTRA CURRICULAR / POSITION OF RESPONSIBILITY
- Technical Head, Bit Brigade Coding Club, MVCE (2024-25). Organized events.

## PERSONAL DETAILS
!kv Date of Birth : 14/03/2004
!kv Father's Name : Mr. Suresh Ramchandra Kulkarni
!kv Gender : Female
!kv Marital Status : Unmarried
!kv Nationality : Indian
!kv Languages Known : English, Hindi, Marathi
!kv Permanent Address : B-12, Sahyadri Vihar Co-op Society, Gulmohar Lane, Pune - 411000

## DECLARATION
I hereby declare that the above information is true to the best of my knowledge and belief.

!sign Place: Pune || (ANANYA S. KULKARNI)
Date:
