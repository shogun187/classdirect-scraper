import pandas as pd
import glob

# Define the path where your Excel files are stored. Adjust the pattern as needed.
excel_files = glob.glob("./*.xlsx")

# Create an empty list to hold the individual dataframes
df_list = []

# Loop over the list of files and read each one into a dataframe
for file in excel_files:
    print('file is ', file)
    df = pd.read_excel(file, engine='openpyxl')
    df_list.append(df)

# Concatenate all the dataframes into one
combined_df = pd.concat(df_list, ignore_index=True)

# Write the combined dataframe to a new Excel file
combined_df.to_excel("combined_output.xlsx", index=False)

print("Combined Excel file created successfully!")